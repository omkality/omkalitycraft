using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32.SafeHandles;

internal static class OwnerTerminal
{
    private static int Main()
    {
        bool first;
        using (var instance = new Mutex(true, @"Local\OmkalityCraftOwnerTui", out first))
        {
            if (!first)
                return Fail("Админка OmkalityCraft уже открыта.");
            return RunTerminal();
        }
    }

    private static int RunTerminal()
    {
        var profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var sshDirectory = Path.Combine(profile, ".ssh");
        var config = Path.Combine(sshDirectory, "omkalitycraft_vps.conf");
        var nativeSsh = Path.Combine(Environment.SystemDirectory, "OpenSSH", "ssh.exe");
        var gitTools = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Git", "usr", "bin");

        ResizeConsole();
        try
        {
            if (!File.Exists(config))
                return Fail("Не найдены настройки SSH для OmkalityCraft.");

            var ssh = Path.Combine(gitTools, "ssh.exe");
            var socket = PrepareAgent(gitTools, sshDirectory);
            if (socket == null)
                ssh = nativeSsh;

            var start = Child(ssh, "-F " + Quote(config) +
                " -o ClearAllForwardings=yes -o ForwardAgent=no -tt omkalitycraft-vps .local/bin/omk-tui-vps-invites", socket);
            start.EnvironmentVariables["TERM"] = "xterm-256color";
            var reports = Child(ssh, "-F " + Quote(config) +
                " -o ClearAllForwardings=yes -o ForwardAgent=no -o BatchMode=yes" +
                " -o ConnectTimeout=8 -o ServerAliveInterval=10 -o ServerAliveCountMax=2" +
                " -T omkalitycraft-vps .local/bin/omk-tui-owner-stream", socket);
            var executable = typeof(OwnerTerminal).Assembly.Location;
            int exitCode;
            using (var download = new OwnerReports(reports, Path.GetDirectoryName(executable)))
                exitCode = Run(start);
            return exitCode == 0 ? 0 : Fail("SSH завершился с кодом " + exitCode + ".");
        }
        catch (Win32Exception error) { return Fail(error.Message); }
        catch (IOException error) { return Fail(error.Message); }
        catch (UnauthorizedAccessException error) { return Fail(error.Message); }
    }

    private sealed class OwnerReports : IDisposable
    {
        private const int MaxCrashBytes = 96 * 1024;
        private const string CrashPrefix = "CRASH ";
        private readonly ProcessStartInfo start;
        private readonly string folder;
        private readonly Thread worker;
        private readonly ManualResetEvent stop = new ManualResetEvent(false);
        private readonly object gate = new object();
        private Process active;
        private Process transfer;
        private Thread downloadWorker;
        private string downloadFolder;
        private volatile DownloadUpdate downloadStatus;
        private long downloadSequence;
        private string saveError;

        internal OwnerReports(ProcessStartInfo start, string folder)
        {
            this.start = start;
            start.CreateNoWindow = true;
            start.RedirectStandardInput = true;
            start.RedirectStandardOutput = true;
            start.RedirectStandardError = true;
            this.folder = folder;
            worker = new Thread(Receive) { IsBackground = true };
            worker.SetApartmentState(ApartmentState.STA);
            worker.Start();
        }

        private void Receive()
        {
            while (!stop.WaitOne(0))
            {
                try
                {
                    using (var process = new Process { StartInfo = start })
                    {
                        lock (gate)
                        {
                            if (stop.WaitOne(0))
                                return;
                            process.Start();
                            active = process;
                        }
                        try
                        {
                            process.ErrorDataReceived += delegate {};
                            process.BeginErrorReadLine();
                            DownloadUpdate sent = null;
                            var heartbeat = Stopwatch.StartNew();
                            PublishStatus(process, ref sent, heartbeat);
                            string line;
                            while (!stop.WaitOne(0) && (line = process.StandardOutput.ReadLine()) != null)
                            {
                                if (line.StartsWith("CLIP ", StringComparison.Ordinal))
                                {
                                    try { CopyInvitation(line.Substring(5)); }
                                    catch (ExternalException) { }
                                }
                                else if (line.StartsWith("CLIP_PATH ", StringComparison.Ordinal))
                                {
                                    try { CopyBackupPath(line.Substring(10)); }
                                    catch (ExternalException) { }
                                }
                                else if (line.StartsWith("DOWNLOAD ", StringComparison.Ordinal))
                                    StartDownload(line.Substring(9));
                                else if (line.Length != 0)
                                    Save(line);
                                PublishStatus(process, ref sent, heartbeat);
                            }
                        }
                        finally
                        {
                            lock (gate)
                            {
                                Kill(process);
                                active = null;
                            }
                        }
                    }
                }
                catch (IOException) { }
                catch (Win32Exception) { }
                if (stop.WaitOne(3000))
                    return;
            }
        }

        private sealed class DownloadUpdate
        {
            internal readonly string Ticket;
            internal readonly string Status;
            internal readonly bool Finished;

            internal DownloadUpdate(string ticket, string status, bool finished)
            {
                Ticket = ticket;
                Status = status;
                Finished = finished;
            }
        }

        private void PublishStatus(Process process, ref DownloadUpdate sent, Stopwatch heartbeat)
        {
            var latest = downloadStatus;
            if (latest != null && (latest != sent ||
                (!latest.Finished && heartbeat.ElapsedMilliseconds >= 2000)))
            {
                process.StandardInput.Write(String.Format(CultureInfo.InvariantCulture,
                    "{0} {1} {2}\n", latest.Ticket, ++downloadSequence, latest.Status));
                process.StandardInput.Flush();
                sent = latest;
                heartbeat.Restart();
            }
        }

        private void StartDownload(string message)
        {
            var fields = message.Split(new[] { ' ' }, 2);
            var id = fields.Length == 2 ? fields[0] : null;
            var encoded = fields[fields.Length - 1];
            if ((id != null && !Regex.IsMatch(id, @"\A[0-9a-f]{32}\z")) ||
                encoded.Length > 5200 || !Regex.IsMatch(encoded, @"\A[A-Za-z0-9+/]+={0,2}\z"))
                return;
            lock (gate)
            {
                if (stop.WaitOne(0))
                    return;
                if (downloadWorker != null && downloadWorker.IsAlive)
                {
                    ReportDownload(id, "busy", true);
                    return;
                }
                ReportDownload(id, "choosing");
                downloadWorker = new Thread(() => Download(id, encoded)) { IsBackground = true };
                downloadWorker.SetApartmentState(ApartmentState.STA);
                downloadWorker.Start();
            }
        }

        private void ReportDownload(string id, string status, bool finished = false)
        {
            if (id != null)
                downloadStatus = new DownloadUpdate(id, status, finished);
        }

        private void Download(string id, string encoded)
        {
            try
            {
                using (var dialog = new FolderBrowserDialog())
                {
                    dialog.Description = "Выбери папку для файла OmkalityCraft";
                    if (downloadFolder != null)
                        dialog.SelectedPath = downloadFolder;
                    if (dialog.ShowDialog() != DialogResult.OK || stop.WaitOne(0))
                    {
                        ReportDownload(id, "cancelled", true);
                        return;
                    }
                    downloadFolder = dialog.SelectedPath;
                }

                ReportDownload(id, "opening");
                byte[] selection = Convert.FromBase64String(encoded);
                bool backup = Regex.IsMatch(Encoding.UTF8.GetString(selection), @"\A\[\s*""backup""\s*,");
                var request = Child(start.FileName,
                    "-n " + start.Arguments + " " + encoded + (backup ? " --checksum" : ""),
                    start.EnvironmentVariables["SSH_AUTH_SOCK"]);
                request.CreateNoWindow = true;
                request.RedirectStandardOutput = true;
                request.RedirectStandardError = true;
                using (var process = new Process { StartInfo = request })
                {
                    lock (gate)
                    {
                        if (stop.WaitOne(0))
                            return;
                        process.Start();
                        transfer = process;
                    }
                    try
                    {
                        process.ErrorDataReceived += delegate {};
                        process.BeginErrorReadLine();
                        SaveTransfer(process, downloadFolder, backup, stop, 900000, 30000, 30000, (received, total) =>
                            ReportDownload(id, String.Format(CultureInfo.InvariantCulture,
                                "copying {0} {1}", received, total)));
                    }
                    finally
                    {
                        lock (gate)
                        {
                            Kill(process);
                            transfer = null;
                        }
                    }
                }
                ReportDownload(id, "done", true);
            }
            catch (ArchiveIntegrityException) { ReportDownload(id, "corrupt", true); }
            catch (TimeoutException) { ReportDownload(id, "timeout", true); }
            catch (OperationCanceledException) { ReportDownload(id, "cancelled", true); }
            catch (FormatException) { ReportDownload(id, "error", true); }
            catch (IOException) { ReportDownload(id, "error", true); }
            catch (Win32Exception) { ReportDownload(id, "error", true); }
            catch (UnauthorizedAccessException) { ReportDownload(id, "error", true); }
        }

        private sealed class ArchiveIntegrityException : IOException { }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool PeekNamedPipe(SafeFileHandle pipe, IntPtr buffer, int capacity,
            IntPtr read, out int available, IntPtr left);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool ReadFile(SafeFileHandle pipe, [Out] byte[] buffer,
            int count, out int received, IntPtr overlapped);

        private static int ReadPipe(SafeFileHandle pipe, byte[] buffer, int count,
            WaitHandle cancelled, Stopwatch clock, int timeout)
        {
            while (true)
            {
                if (cancelled.WaitOne(0))
                    throw new OperationCanceledException();
                if (clock.ElapsedMilliseconds >= timeout)
                    throw new TimeoutException();

                int available;
                if (!PeekNamedPipe(pipe, IntPtr.Zero, 0, IntPtr.Zero, out available, IntPtr.Zero))
                {
                    int error = Marshal.GetLastWin32Error();
                    if (error == 109 || error == 232)  // The writer closed its pipe.
                        return 0;
                    throw new Win32Exception(error);
                }
                if (available > 0)
                {
                    int received;
                    // This is the only reader. Read no more than is already in the pipe.
                    if (!ReadFile(pipe, buffer, Math.Min(count, available), out received, IntPtr.Zero))
                        throw new Win32Exception(Marshal.GetLastWin32Error());
                    return received;
                }
                cancelled.WaitOne(10);
            }
        }

        private static void SaveTransfer(Process process, string selectedFolder, bool backup,
            WaitHandle cancelled, int headerTimeout, int idleTimeout, int completionTimeout,
            Action<long, long> progress)
        {
            var stream = (FileStream)process.StandardOutput.BaseStream;
            var pipe = stream.SafeFileHandle;
            var buffer = new byte[256 * 1024];
            var header = new StringBuilder();
            var deadline = Stopwatch.StartNew();
            while (true)
            {
                if (ReadPipe(pipe, buffer, 1, cancelled, deadline, headerTimeout) == 0)
                    throw new IOException("Сервер закрыл передачу до заголовка.");
                int symbol = buffer[0];
                if (symbol == '\n')
                    break;
                if (symbol < 32 || symbol > 126 || header.Length >= 235)
                    throw new IOException("Сервер не подтвердил файл.");
                header.Append((char)symbol);
            }
            if (header.ToString() == "OMK-ERROR backup_integrity")
                throw new ArchiveIntegrityException();
            var fields = Regex.Match(header.ToString(),
                @"\AOMK-FILE ([A-Za-z0-9][A-Za-z0-9._-]{0,127}) ([0-9]{1,19})(?: ([a-f0-9]{64}))?\z");
            long remaining;
            if (!fields.Success || !Int64.TryParse(fields.Groups[2].Value, out remaining) || remaining <= 0)
                throw new IOException("Сервер передал неверный размер файла.");
            long total = remaining;
            var name = fields.Groups[1].Value;
            var expected = fields.Groups[3].Value;
            if (backup && expected.Length == 0)
                throw new ArchiveIntegrityException();
            var destination = Path.Combine(selectedFolder, name);
            if (File.Exists(destination))
            {
                destination = Path.Combine(selectedFolder, Path.GetFileNameWithoutExtension(name) +
                    "-" + Guid.NewGuid().ToString("N").Substring(0, 8) + Path.GetExtension(name));
            }
            var temporary = Path.Combine(selectedFolder, ".omk-" + Guid.NewGuid().ToString("N") + ".part");
            bool created = false;
            try
            {
                using (var output = new FileStream(temporary, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None))
                {
                    created = true;
                    var clock = Stopwatch.StartNew();
                    progress(0, total);
                    while (remaining > 0)
                    {
                        deadline.Restart();
                        int count = ReadPipe(pipe, buffer, (int)Math.Min(remaining, buffer.Length),
                            cancelled, deadline, idleTimeout);
                        if (count == 0)
                            throw new EndOfStreamException("Передача файла прервалась.");
                        output.Write(buffer, 0, count);
                        remaining -= count;
                        if (remaining == 0 || total - remaining == count || clock.ElapsedMilliseconds >= 250)
                        {
                            progress(total - remaining, total);
                            clock.Restart();
                        }
                    }
                    deadline.Restart();
                    if (ReadPipe(pipe, buffer, 1, cancelled, deadline, completionTimeout) != 0)
                        throw new IOException("Передача файла не подтверждена.");
                    while (!process.HasExited)
                    {
                        if (cancelled.WaitOne(10))
                            throw new OperationCanceledException();
                        if (deadline.ElapsedMilliseconds >= completionTimeout)
                            throw new TimeoutException();
                    }
                    if (process.ExitCode != 0)
                        throw new IOException("Передача файла не подтверждена.");
                    output.Flush(true);
                    if (expected.Length != 0)
                    {
                        output.Position = 0;
                        using (var sha256 = SHA256.Create())
                        {
                            var actual = BitConverter.ToString(sha256.ComputeHash(output)).Replace("-", "");
                            if (!String.Equals(actual, expected, StringComparison.OrdinalIgnoreCase))
                                throw new ArchiveIntegrityException();
                        }
                    }
                }
                if (cancelled.WaitOne(0))
                    throw new OperationCanceledException();
                File.Move(temporary, destination);
                created = false;
            }
            finally
            {
                if (created)
                {
                    try { File.Delete(temporary); }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
            }
        }

        private void Save(string line)
        {
            bool crash = line.StartsWith(CrashPrefix, StringComparison.Ordinal);
            const int crashHeader = 6 + 32 + 1;
            string destination = Path.Combine(folder, "OmkalityCraft-Wipe.log");
            if (crash)
            {
                if (line.Length <= crashHeader || line.Length > crashHeader + MaxCrashBytes * 4 / 3 ||
                    line[crashHeader - 1] != ' ')
                    return;
                var id = line.Substring(CrashPrefix.Length, 32);
                if (!Regex.IsMatch(id, @"\A[0-9a-f]{32}\z"))
                    return;
                destination = Path.Combine(folder, "CrashReports", "client-crash-" + id + ".json");
                line = line.Substring(crashHeader);
            }
            else if (line.Length > 11000)
                return;
            byte[] data;
            try { data = Convert.FromBase64String(line); }
            catch (FormatException) { return; }
            if (crash
                ? data.Length < 2 || data.Length > MaxCrashBytes || data[0] != '{' || data[data.Length - 1] != '}'
                : data.Length > 8192 ||
                    !Encoding.UTF8.GetString(data).StartsWith("OmkalityCraft | World reset |", StringComparison.Ordinal))
                return;

            var temporary = destination + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                if (crash)
                {
                    var directory = Directory.CreateDirectory(Path.GetDirectoryName(destination));
                    if ((directory.Attributes & FileAttributes.ReparsePoint) != 0)
                        throw new IOException("CrashReports is a redirected directory.");
                }
                using (var file = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write))
                    file.Write(data, 0, data.Length);
                if (File.Exists(destination))
                    File.Replace(temporary, destination, null);
                else
                    File.Move(temporary, destination);
                if (saveError == destination)
                    saveError = null;
            }
            catch (IOException) { saveError = destination; }
            catch (UnauthorizedAccessException) { saveError = destination; }
            finally
            {
                try { File.Delete(temporary); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }

        private static void Kill(Process process)
        {
            try { if (!process.HasExited) process.Kill(); }
            catch (Win32Exception) { }
            catch (InvalidOperationException) { }
        }

        public void Dispose()
        {
            stop.Set();
            lock (gate)
            {
                if (active != null)
                    Kill(active);
                if (transfer != null)
                    Kill(transfer);
            }
            if (worker.Join(3000) && (downloadWorker == null || downloadWorker.Join(500)))
                stop.Dispose();
            if (saveError != null)
                Console.Error.WriteLine("Не удалось сохранить файл " + saveError);
        }
    }

    internal static bool CopyInvitation(string encoded)
    {
        if (encoded.Length > 172)
            return false;
        byte[] bytes;
        try { bytes = Convert.FromBase64String(encoded); }
        catch (FormatException) { return false; }
        if (bytes.Length == 0 || bytes.Length > 128)
            return false;
        foreach (byte symbol in bytes)
        {
            if (!(symbol >= 'A' && symbol <= 'Z' || symbol >= 'a' && symbol <= 'z' ||
                  symbol >= '0' && symbol <= '9' || symbol == '_' || symbol == '-'))
                return false;
        }
        Clipboard.SetText(Encoding.ASCII.GetString(bytes), TextDataFormat.UnicodeText);
        return true;
    }

    internal static bool CopyBackupPath(string encoded)
    {
        if (encoded.Length > 684)
            return false;
        byte[] bytes;
        try { bytes = Convert.FromBase64String(encoded); }
        catch (FormatException) { return false; }
        var path = Encoding.ASCII.GetString(bytes);
        if (bytes.Length > 512 || !Regex.IsMatch(path, @"\A/[A-Za-z0-9._/-]+\.zip\z") ||
            path.Contains("/../") || path.Contains("/./"))
            return false;
        Clipboard.SetText(path, TextDataFormat.UnicodeText);
        return true;
    }

    private static string PrepareAgent(string gitTools, string sshDirectory)
    {
        var agent = Path.Combine(gitTools, "ssh-agent.exe");
        var add = Path.Combine(gitTools, "ssh-add.exe");
        var key = Path.Combine(sshDirectory, "id_ed25519_omkalitycraft_vps");
        if (!File.Exists(agent) || !File.Exists(add) || !File.Exists(Path.Combine(gitTools, "ssh.exe")) ||
            !File.Exists(key) || !File.Exists(key + ".pub"))
            return null;

        var socket = Path.Combine(sshDirectory, "omk-tui-agent.sock").Replace('\\', '/');
        using (var gate = new Mutex(false, @"Local\OmkalityCraftOwnerTuiAgent"))
        {
            var acquired = false;
            try
            {
                try { acquired = gate.WaitOne(TimeSpan.FromSeconds(90)); }
                catch (AbandonedMutexException) { acquired = true; }
                if (!acquired)
                    return null;

                if (Probe(add, "-l", socket) == 2)
                {
                    if (File.Exists(socket))
                        File.Delete(socket);
                    var start = Child(agent, "-D -a " + Quote(socket) + " -t 2h", socket);
                    start.CreateNoWindow = true;
                    start.RedirectStandardInput = true;
                    start.RedirectStandardOutput = true;
                    start.RedirectStandardError = true;
                    using (var process = Process.Start(start))
                    {
                        for (int i = 0; i < 20; i++)
                        {
                            if (Probe(add, "-l", socket) != 2)
                                break;
                            if (process.HasExited)
                                return null;
                            Thread.Sleep(100);
                        }
                    }
                }

                if (Probe(add, "-T " + Quote(key + ".pub"), socket) == 0)
                    return socket;
                if (Probe(add, "-l", socket) == 2)
                    return null;
                return Run(Child(add, "-t 2h " + Quote(key), socket)) == 0 ? socket : null;
            }
            finally
            {
                if (acquired)
                    gate.ReleaseMutex();
            }
        }
    }

    private static int Probe(string exe, string args, string socket)
    {
        var start = Child(exe, args, socket);
        start.CreateNoWindow = true;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        return Run(start);
    }

    private static ProcessStartInfo Child(string exe, string args, string socket)
    {
        var start = new ProcessStartInfo(exe, args) { UseShellExecute = false };
        start.EnvironmentVariables.Remove("SSH_AGENT_PID");
        if (socket == null)
            start.EnvironmentVariables.Remove("SSH_AUTH_SOCK");
        else
            start.EnvironmentVariables["SSH_AUTH_SOCK"] = socket;
        return start;
    }

    private static int Run(ProcessStartInfo start)
    {
        using (var process = Process.Start(start))
        {
            process.WaitForExit();
            return process.ExitCode;
        }
    }

    private static string Quote(string argument) { return "\"" + argument + "\""; }

    private static void ResizeConsole()
    {
        try
        {
            if (Console.IsOutputRedirected)
                return;
            Console.Title = "OmkalityCraft - Owner TUI";
            int width = Math.Max(Console.WindowWidth, Math.Min(136, Console.LargestWindowWidth));
            int height = Math.Max(Console.WindowHeight, Math.Min(35, Console.LargestWindowHeight));
            Console.SetBufferSize(Math.Max(width, Console.BufferWidth), Math.Max(height, Console.BufferHeight));
            Console.SetWindowSize(width, height);
        }
        catch (IOException) { }
        catch (ArgumentOutOfRangeException) { }
        catch (PlatformNotSupportedException) { }
    }

    private static int Fail(string message)
    {
        Console.Error.WriteLine(message);
        if (!Console.IsInputRedirected)
        {
            Console.Error.WriteLine("Нажми Enter, чтобы закрыть окно.");
            Console.ReadLine();
        }
        return 1;
    }
}
