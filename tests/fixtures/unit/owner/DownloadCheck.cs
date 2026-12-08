using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;

internal static class DownloadCheck
{
    private static int Main(string[] args)
    {
        if (args[0] == "write")
            return Write(args[1], args[2]);

        var method = typeof(OwnerTerminal).GetNestedType("OwnerReports", BindingFlags.NonPublic)
            .GetMethod("SaveTransfer", BindingFlags.NonPublic | BindingFlags.Static);
        var start = new ProcessStartInfo(typeof(DownloadCheck).Assembly.Location,
            "write " + args[0] + " \"" + args[2] + "\"") {
                UseShellExecute = false, RedirectStandardOutput = true, CreateNoWindow = true
            };
        using (var child = Process.Start(start))
        using (var cancel = new ManualResetEvent(false))
        {
            Action<long, long> progress = (done, total) => {
                if (args[0] == "cancel" && done > 0) cancel.Set();
            };
            try
            {
                var parameters = method.GetParameters().Length == 3
                    ? new object[] { child, args[1], progress }
                    : new object[] { child, args[1], true, cancel, 650, 400, 400, progress };
                method.Invoke(null, parameters);
                Console.WriteLine("saved");
            }
            catch (TargetInvocationException error)
            {
                Console.WriteLine(error.InnerException.GetType().Name);
            }
            finally
            {
                if (!child.HasExited) child.Kill();
                child.WaitForExit();
            }
        }
        return 0;
    }

    private static int Write(string mode, string wire)
    {
        if (mode == "header") Thread.Sleep(1800);
        var bytes = File.ReadAllBytes(wire);
        var output = Console.OpenStandardOutput();
        int header = Array.IndexOf(bytes, (byte)'\n') + 1;
        if (mode == "slow" || mode == "idle" || mode == "cancel")
        {
            output.Write(bytes, 0, header);
            for (int position = header; position < bytes.Length;)
            {
                int count = Math.Min(16, bytes.Length - position);
                output.Write(bytes, position, count);
                output.Flush();
                position += count;
                Thread.Sleep(mode == "slow" ? 65 : 1800);
            }
        }
        else
        {
            output.Write(bytes, 0, bytes.Length);
            output.Flush();
        }
        if (mode == "after") Thread.Sleep(1800);
        return 0;
    }
}
