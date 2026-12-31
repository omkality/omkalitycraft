mod backend;
mod backup_panel;
mod branding;
mod client_reports;
#[cfg(not(windows))]
mod file_download;
mod game_console;
mod invitations;
mod moderation;
#[cfg(not(windows))]
mod owner_session;
mod protocol;
mod restrictions;
mod save_world;
mod startup;
mod tps_grid;
mod ui;
mod wipe_report;
mod world_reset;

use backend::{Backend, ModerationRefresh, Reply, Request};
use ratatui::{
    Terminal,
    backend::TestBackend,
    crossterm::event::{self, Event, KeyCode, KeyEventKind, KeyModifiers},
};
use std::{
    env,
    ffi::OsString,
    io,
    path::PathBuf,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};
use ui::{App, Confirmation};

struct Options {
    backend: Option<Backend>,
    snapshot: Option<PathBuf>,
    branding_header: bool,
    window_index: usize,
    reports: wipe_report::Destination,
    #[cfg(not(windows))]
    clipboard_socket: Option<PathBuf>,
}

fn options() -> Result<Option<Options>, String> {
    let mut args = env::args_os().skip(1);
    let sidecar = startup::defaults()?;
    let mut python = sidecar
        .as_ref()
        .map(|v| v.python.clone().into_os_string())
        .unwrap_or_else(|| OsString::from(if cfg!(windows) { "python" } else { "python3" }));
    let mut repo = sidecar
        .as_ref()
        .map(|v| v.repo.clone())
        .unwrap_or(env::current_dir().map_err(|_| "Не удалось определить рабочую папку")?);
    let mut config = sidecar.map(|v| v.config);
    let mut demo = false;
    let mut snapshot = None;
    let mut branding_header = true;
    let mut window_index = 0;
    let mut export_dir = None;
    #[cfg(not(windows))]
    let mut clipboard_socket = None;
    while let Some(arg) = args.next() {
        match arg.to_str() {
            Some("--help" | "-h") => {
                println!(
                    "omk-tui --repo PATH --python EXECUTABLE --config PATH\n        [--snapshot FILE.svg] [--compact-header] [--window 5m|15m|1h|3h]\nomk-tui --demo [--snapshot FILE.svg] [--compact-header] [--window 5m|15m|1h|3h]\n\n← → server / 1 players / 2 TPS / 3 save / 4 restrictions (u unban, n unmute) / 5 backups / 6 crash reports / k kick / b ban / m mute / s statistics / i invite / r refresh / t period\nForge console: v in a server, Up/Down history, Left/Right edit, Enter review/confirm.\nEsc goes back; from the main menu it asks before closing.\nTPS history: 5m / 15m / 1h / 3h, refresh every 5 seconds.\nRun locally on the owner host (or inside an SSH terminal). See docs/OWNER_TUI.md."
                );
                return Ok(None);
            }
            Some("--demo") => demo = true,
            Some("--branding-header") => branding_header = true,
            Some("--compact-header") => branding_header = false,
            Some("--window") => {
                let key = args.next().ok_or("--window требует 5m, 15m, 1h или 3h")?;
                window_index = protocol::TPS_WINDOWS
                    .iter()
                    .position(|w| Some(w.key) == key.to_str())
                    .ok_or("--window требует 5m, 15m, 1h или 3h")?;
            }
            Some("--python") => python = args.next().ok_or("--python требует путь")?,
            Some("--repo") => repo = PathBuf::from(args.next().ok_or("--repo требует путь")?),
            Some("--config") => {
                config = Some(PathBuf::from(args.next().ok_or("--config требует путь")?))
            }
            Some("--snapshot") => {
                snapshot = Some(PathBuf::from(args.next().ok_or("--snapshot требует путь")?))
            }
            Some("--windows-report-dir") => {
                let path = PathBuf::from(args.next().ok_or("--windows-report-dir требует путь")?);
                if !path.is_absolute() {
                    return Err("--windows-report-dir требует абсолютный путь".into());
                }
                export_dir = Some(path);
            }
            #[cfg(not(windows))]
            Some("--clipboard-socket") => {
                let path = PathBuf::from(args.next().ok_or("--clipboard-socket требует путь")?);
                if !path.is_absolute() {
                    return Err("--clipboard-socket требует абсолютный путь".into());
                }
                clipboard_socket = Some(path);
            }
            _ => return Err("Неизвестный аргумент; используйте --help".into()),
        }
    }
    if env::args_os().len() == 1 && config.is_none() {
        use std::io::IsTerminal;
        if io::stdin().is_terminal() && io::stdout().is_terminal() {
            demo = true;
        }
    }
    if demo && config.is_some() {
        return Err("--demo и --config несовместимы".into());
    }
    Ok(Some(Options {
        backend: if demo {
            None
        } else {
            Some(Backend {
                python,
                repo,
                config: config.ok_or("Укажите --config или --demo")?,
                windows_report_dir: export_dir.clone(),
            })
        },
        snapshot,
        branding_header,
        window_index,
        reports: wipe_report::Destination { export_dir },
        #[cfg(not(windows))]
        clipboard_socket,
    }))
}

struct Pending {
    cancel: Arc<AtomicBool>,
    receiver: mpsc::Receiver<Result<Reply, String>>,
    handle: Option<thread::JoinHandle<()>>,
    mutating: bool,
    reset_step: Option<&'static str>,
    player_stats: bool,
    game_command: bool,
    overview: bool,
    activity: &'static str,
    progress: mpsc::Receiver<world_reset::Progress>,
}
impl Pending {
    fn start(backend: Backend, request: Request) -> Self {
        let reset_step = match &request {
            Request::WorldReset(action) => Some(action.command),
            _ => None,
        };
        let player_stats = matches!(&request, Request::PlayerStats { .. });
        let game_command = matches!(&request, Request::GameCommand { .. });
        let activity = match &request {
            Request::Overview(..) => "Обновляем обзор",
            Request::WorldReset(action) if action.mutating() => "Проверяем состояние мира",
            Request::WorldReset(_) => "Читаем список миров",
            Request::Invite => "Создаём приглашение",
            Request::GameCommand { .. } => "Выполняем игровую команду",
            Request::PlayerStats { .. } => "Загружаем статистику игрока",
            Request::Restrictions => "Загружаем баны и муты",
            Request::ClientReports => "Читаем краш-отчёты",
            Request::ExportClientReport(_) => "Выгружаем краш-отчёт",
            Request::Moderation(..) => "Применяем команду модерации",
            Request::Console { command, .. } => match command.as_str() {
                "save" => "Сохраняем мир",
                "tps" => "Читаем TPS по мирам",
                "invites" => "Загружаем приглашения",
                "backup-status" | "backups" => "Читаем резервные копии",
                "backup-create" => "Создаём и проверяем резервную копию",
                "server-start" => "Запускаем сервер и ждём игровое подключение",
                "server-stop" => "Создаём и проверяем копию перед остановкой",
                _ => "Обновляем список игроков",
            },
        };
        let overview = matches!(&request, Request::Overview(..));
        let mutating = matches!(&request, Request::WorldReset(a) if a.mutating())
            || matches!(&request, Request::Console { command, .. } if matches!(command.as_str(), "save" | "backup-create" | "server-start" | "server-stop"))
            || matches!(&request, Request::Moderation(..) | Request::Invite)
            || game_command;
        let cancel = Arc::new(AtomicBool::new(false));
        let c = cancel.clone();
        let (sender, receiver) = mpsc::channel();
        let (progress_sender, progress) = mpsc::channel();
        let handle = thread::spawn(move || {
            let report = |value| {
                let _ = progress_sender.send(value);
            };
            let _ = sender.send(
                backend.request_reporting(
                    request,
                    c,
                    reset_step
                        .filter(|step| *step != "inspect")
                        .map(|_| &report as &dyn Fn(world_reset::Progress)),
                ),
            );
        });
        Self {
            cancel,
            receiver,
            handle: Some(handle),
            mutating,
            reset_step,
            player_stats,
            game_command,
            overview,
            activity,
            progress,
        }
    }
}
impl Drop for Pending {
    fn drop(&mut self) {
        self.cancel.store(true, Ordering::Relaxed);
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
    }
}

fn main() {
    if let Err(error) = execute() {
        eprintln!(
            "omk-tui: {error}\nЗапуск: omk-tui --demo или omk-tui --repo PATH --python EXE --config PATH."
        );
        startup::pause_on_double_click();
        std::process::exit(1);
    }
}

fn execute() -> Result<(), String> {
    let Some(options) = options()? else {
        return Ok(());
    };
    let mut app = App::new(options.backend.is_none());
    app.branding_header = options.branding_header;
    app.window_index = options.window_index;
    if app.demo {
        app.accept(protocol::Overview::parse(include_bytes!(
            "../fixtures/demo.json"
        ))?);
        app.accept_history(Some(demo_history(app.window())));
    }
    if app.demo && env::args_os().len() == 1 {
        app.set_menu_message("Демо: подключение к серверу не настроено.\nДля подключения укажите --repo, --python и --config.\nКоманды в демо отключены.".into());
    }
    if let Some(path) = options.snapshot {
        if let Some(backend) = options.backend {
            match backend.request(
                Request::Overview(None, app.window()),
                Arc::new(AtomicBool::new(false)),
            )? {
                Reply::Overview(v, history) if v.ok => {
                    app.accept(v);
                    app.accept_history(history);
                }
                _ => return Err("Backend не вернул рабочий обзор".into()),
            }
        }
        return snapshot(&mut app, path);
    }
    #[cfg(windows)]
    startup::widen_standalone_console();
    let mut terminal = ratatui::init();
    let result = interactive(
        &mut terminal,
        &mut app,
        options.backend,
        &options.reports,
        #[cfg(not(windows))]
        options.clipboard_socket.as_deref(),
    );
    ratatui::restore();
    result.map_err(|_| "Ошибка терминала; результат незавершённой команды неизвестен".into())
}

const COPY_FAILED: &str = "Не удалось скопировать в буфер обмена.";

#[cfg(windows)]
const COPY_PENDING: &str = "Копирование в буфер…";

#[cfg(windows)]
struct ClipboardCopy {
    receiver: mpsc::Receiver<bool>,
    deadline: Instant,
}

#[cfg(windows)]
impl ClipboardCopy {
    fn start(code: String) -> Self {
        let (sender, receiver) = mpsc::channel();
        let deadline = Instant::now() + Duration::from_secs(2);
        let _ = thread::Builder::new().spawn(move || {
            let copied = backend::copy_clipboard(&code, deadline).unwrap_or(false);
            let _ = sender.send(copied);
        });
        Self { receiver, deadline }
    }

    fn status(&self) -> Option<&'static str> {
        match self.receiver.try_recv() {
            Ok(true) => Some("Скопировано в буфер обмена."),
            Err(mpsc::TryRecvError::Empty) if Instant::now() < self.deadline => None,
            _ => Some(COPY_FAILED),
        }
    }
}

fn interactive(
    terminal: &mut ratatui::DefaultTerminal,
    app: &mut App,
    backend: Option<Backend>,
    reports: &wipe_report::Destination,
    #[cfg(not(windows))] clipboard_socket: Option<&std::path::Path>,
) -> io::Result<()> {
    let mut pending = backend
        .as_ref()
        .map(|b| Pending::start(b.clone(), Request::Overview(None, app.window())));
    let mut name_lookup: Option<Pending> = None;
    let mut background: Option<Pending> = None;
    let mut next_refresh = Instant::now() + Duration::from_secs(5);
    let mut next_section_refresh = next_refresh;
    #[cfg(not(windows))]
    let mut session = clipboard_socket
        .filter(|_| cfg!(target_os = "linux"))
        .map(owner_session::Session::new);
    #[cfg(windows)]
    let mut clipboard_copy: Option<ClipboardCopy> = None;
    loop {
        if let Some(work) = &background {
            match work.receiver.try_recv() {
                Ok(Ok(Reply::Console(value))) => {
                    app.accept_section_refresh(value);
                    background = None;
                }
                Ok(Ok(Reply::Overview(value, history))) if value.ok => {
                    let failed = app.failed;
                    app.accept(value);
                    app.accept_history(history);
                    app.failed = failed;
                    background = None;
                }
                Err(mpsc::TryRecvError::Empty) => {}
                _ => {
                    if !work.overview {
                        app.section_unavailable();
                    }
                    background = None;
                }
            }
        }
        if let Some(lookup) = &name_lookup {
            let names = match lookup.receiver.try_recv() {
                Ok(Ok(Reply::Console(v))) => Some(v.player_names()),
                Err(mpsc::TryRecvError::Empty) => None,
                _ => Some(None),
            };
            if let Some(names) = names {
                if let Some(form) = &mut app.moderation {
                    form.finish_name_lookup(names);
                }
                name_lookup = None;
            }
        }
        #[cfg(windows)]
        if let Some(status) = clipboard_copy.as_ref().and_then(ClipboardCopy::status) {
            if let Some(panel) = &mut app.backups {
                panel.notice(status);
            } else {
                let page = app.command_page_mut();
                page.message = page.message.replacen(COPY_PENDING, status, 1);
            }
            clipboard_copy = None;
        }
        #[cfg(windows)]
        let copying = clipboard_copy.is_some();
        #[cfg(not(windows))]
        let copying = false;
        app.loading = pending.is_some() || name_lookup.is_some() || copying;
        app.activity = pending.as_ref().map(|work| work.activity);
        app.resetting = pending
            .as_ref()
            .and_then(|work| work.reset_step)
            .filter(|step| *step != "inspect");
        if let Some(work) = &pending {
            if let Some(progress) = work.progress.try_iter().last() {
                app.reset_progress = Some(progress);
            }
            match work.receiver.try_recv() {
                Ok(result) => {
                    match result {
                        Ok(Reply::Overview(v, history)) if v.ok => {
                            app.accept(v);
                            app.accept_history(history);
                        }
                        Ok(Reply::Overview(_, _)) => {
                            app.failed = true;
                            app.set_menu_message("Обзор недоступен. Проверьте настройки админки и права.\nr — повторить чтение.".into());
                        }
                        Ok(Reply::Moderation(v, section)) => {
                            match section {
                                Some(ModerationRefresh::Membership(command, message)) => {
                                    app.refresh_section(&command, message);
                                }
                                Some(ModerationRefresh::Restrictions(snapshot)) => {
                                    app.show_restrictions(snapshot);
                                }
                                Some(ModerationRefresh::Invitations(rows)) => {
                                    app.show_invitations(rows);
                                }
                                None => {}
                            }
                            app.failed = !v.ok;
                            app.show_detail(v.message());
                        }
                        Ok(Reply::Restrictions(snapshot)) => {
                            app.failed = !snapshot.ok;
                            app.show_restrictions(Some(snapshot));
                        }
                        Ok(Reply::ClientReports(listing)) => {
                            if let Some(panel) = &mut app.client_reports {
                                panel.listed(listing);
                            }
                        }
                        Ok(Reply::ClientReportExport(export)) => {
                            if let Some(panel) = &mut app.client_reports {
                                panel.exported(export);
                            }
                        }
                        Ok(Reply::PlayerStats(v)) => {
                            let ok = v.ok;
                            let message = v.message();
                            app.finish_player_stats(
                                if ok { Ok(message) } else { Err(message) },
                                Instant::now(),
                            );
                        }
                        Ok(Reply::Invitation(v)) => {
                            app.failed = !v.ok;
                            #[cfg(windows)]
                            {
                                app.show_detail(v.message(v.code().map(|_| COPY_PENDING)));
                                clipboard_copy =
                                    v.code().map(|code| ClipboardCopy::start(code.to_owned()));
                            }
                            #[cfg(not(windows))]
                            {
                                let status = v
                                    .code()
                                    .map(|code| clipboard_status(code, clipboard_socket));
                                app.show_detail(v.message(status));
                            }
                        }
                        Ok(Reply::WorldReset(v)) => {
                            app.failed = !v.ok;
                            let report = v.needs_report().then(|| reports.save(&v.report()));
                            let form = world_reset::Form::new(v);
                            app.world_reset = Some(if let Some(report) = report {
                                form.with_report(report)
                            } else {
                                form
                            });
                        }
                        Ok(Reply::Console(v)) if v.ok && v.command == "tps" => {
                            app.failed = false;
                            app.show_forge_tps(&v.server_id, &v.output);
                        }
                        Ok(Reply::Console(v)) if v.command == "invites" => {
                            app.failed = !v.ok;
                            app.show_invitations(v.invitations);
                        }
                        Ok(Reply::Console(v)) if v.command == "backups" => {
                            app.failed = !v.ok;
                            #[cfg(not(windows))]
                            let windows_downloads = clipboard_socket.is_some();
                            #[cfg(windows)]
                            let windows_downloads = false;
                            let mut panel =
                                backup_panel::Panel::new(v.server_id, windows_downloads);
                            if let Some(rows) = v.backups {
                                panel.list(rows);
                            } else {
                                panel.notice("Список копий недоступен.");
                            }
                            app.backups = Some(panel);
                        }
                        Ok(Reply::Console(v)) if v.command == "backup-create" => {
                            app.failed = !v.ok;
                            if let Some(panel) = &mut app.backups {
                                if let Some(row) =
                                    v.backups.and_then(|rows| rows.into_iter().next())
                                {
                                    panel.created(row);
                                } else {
                                    panel.notice(
                                        "Готовность архива не подтверждена. Обновите список.",
                                    );
                                }
                            } else {
                                app.show_detail(if v.ok {
                                    v.output
                                } else {
                                    "Готовность архива не подтверждена.".into()
                                });
                            }
                        }
                        Ok(Reply::Console(v))
                            if matches!(v.command.as_str(), "server-start" | "server-stop") =>
                        {
                            app.failed = !v.ok;
                            let message = if v.ok {
                                v.output
                            } else if v.error.as_deref() == Some("backup_failed") {
                                "Создать проверенную копию не удалось. Команда остановки не отправлена.".into()
                            } else {
                                "Состояние сервера не подтверждено. Обновите обзор.".into()
                            };
                            next_refresh = Instant::now();
                            app.show_detail(format!("{} · {message}", v.server_id.to_uppercase()));
                        }
                        Ok(Reply::Console(v)) if work.game_command => {
                            app.failed = !v.ok;
                            if let Some(panel) = &mut app.game_console {
                                panel.finish(v);
                            }
                        }
                        Ok(Reply::Console(v)) => {
                            app.failed = !v.ok;
                            if v.command == "roster" {
                                next_section_refresh = Instant::now() + Duration::from_secs(5);
                            }
                            let message = if let Some(list) = v.membership_message() {
                                list
                            } else if v.command == "roster" {
                                ui::ROSTER_UNAVAILABLE.into()
                            } else if v.ok {
                                format!(
                                    "Сервер: {}\nКоманда: {}\n\nОтвет сервера:\n{}{}",
                                    v.server_id,
                                    v.command,
                                    v.output,
                                    if v.command == "save" {
                                        "\n\nПроверенные архивы доступны в разделе 5."
                                    } else {
                                        ""
                                    }
                                )
                            } else {
                                format!(
                                    "Команда {} не подтверждена.\nПроверьте конфигурацию RCON и сервер.\n{}",
                                    v.command,
                                    if v.effect == "unknown" {
                                        "Сохранение могло выполниться. Автоповтора нет."
                                    } else {
                                        "Изменений команда не запрашивала."
                                    }
                                )
                            };
                            if v.command == "save" {
                                app.show_detail(message);
                            } else {
                                app.show_section(v.command, message);
                            }
                        }
                        Err(_) if work.player_stats => {
                            app.finish_player_stats(
                                Err("Не удалось загрузить статистику.".into()),
                                Instant::now(),
                            );
                        }
                        Err(_) if work.game_command => {
                            app.failed = true;
                            if let Some(panel) = &mut app.game_console {
                                panel.lost_reply();
                            }
                        }
                        Err(error) => {
                            app.failed = true;
                            let message = request_error(&error, work, reports);
                            if work.overview {
                                app.set_menu_message(message);
                            } else if let Some(panel) = &mut app.client_reports {
                                panel.error(message);
                            } else {
                                app.show_detail(message);
                            }
                        }
                    }
                    pending = None;
                    app.loading = false;
                    app.resetting = None;
                    app.reset_progress = None;
                }
                Err(mpsc::TryRecvError::Disconnected) if work.player_stats => {
                    app.finish_player_stats(
                        Err("Не удалось загрузить статистику.".into()),
                        Instant::now(),
                    );
                    pending = None;
                    app.loading = false;
                }
                Err(mpsc::TryRecvError::Disconnected) => {
                    app.failed = true;
                    let message = request_error(
                        "Рабочий процесс завершился без ответа. Результат команды неизвестен.",
                        work,
                        reports,
                    );
                    if work.game_command {
                        if let Some(panel) = &mut app.game_console {
                            panel.lost_reply();
                        }
                    } else if work.overview {
                        app.set_menu_message(message);
                    } else if let Some(panel) = &mut app.client_reports {
                        panel.error(message);
                    } else {
                        app.show_detail(message);
                    }
                    pending = None;
                    app.loading = false;
                    app.resetting = None;
                    app.reset_progress = None;
                }
                Err(mpsc::TryRecvError::Empty) => {}
            }
        }
        #[cfg(not(windows))]
        if let Some(download) = &mut app.download {
            download.poll();
        }
        #[cfg(not(windows))]
        if let Some(session) = &mut session {
            let busy = pending.as_ref().is_some_and(|work| !work.overview)
                || app
                    .download
                    .as_ref()
                    .is_some_and(file_download::Download::in_progress);
            match session.poll(busy) {
                owner_session::State::Finished => return Ok(()),
                owner_session::State::Paused => {
                    // Drain replies above, but do not draw or start new requests.
                    thread::sleep(Duration::from_millis(250));
                    continue;
                }
                owner_session::State::Active => {}
            }
        }
        terminal.draw(|f| ui::draw(f, app))?;
        let mut request = None;
        let event = if event::poll(Duration::from_millis(100))? {
            Some(event::read()?)
        } else {
            None
        };
        if matches!(event, Some(Event::Resize(..))) {
            terminal.clear()?;
        }
        if let Some(Event::Key(key)) = event {
            let repeat_edit = key.kind == KeyEventKind::Repeat
                && app.game_console.is_some()
                && matches!(
                    key.code,
                    KeyCode::Up
                        | KeyCode::Down
                        | KeyCode::Left
                        | KeyCode::Right
                        | KeyCode::Delete
                        | KeyCode::Backspace
                );
            if key.kind != KeyEventKind::Press && !repeat_edit {
                continue;
            }
            if key.code == KeyCode::Esc {
                if app.live_section() == Some("backup-status") {
                    drop(background.take());
                }
                if app.client_reports.take().is_some() {
                    if pending.as_ref().is_some_and(|work| !work.overview) {
                        drop(pending.take());
                    }
                    continue;
                }
                if app.dismiss_dialog() {
                    if app.moderation.is_none() {
                        name_lookup = None;
                    }
                    continue;
                }
                if pending.as_ref().is_some_and(|work| work.mutating) {
                    continue;
                }
                if pending.as_ref().is_some_and(|work| !work.overview) {
                    drop(pending.take());
                } else {
                    app.back_or_confirm_exit();
                }
                continue;
            }
            if key.modifiers.contains(KeyModifiers::CONTROL) {
                if let Some(panel) = &mut app.game_console {
                    panel.control(key.code);
                }
                continue;
            }
            if app.live_section() == Some("mirrors") {
                if key.code == KeyCode::Char('r') {
                    next_section_refresh = Instant::now();
                }
                continue;
            }
            if pending
                .as_ref()
                .is_some_and(|work| work.reset_step.is_some())
            {
                continue;
            }
            if let Some(form) = &mut app.world_reset {
                if let Some(action) = form.key(key.code) {
                    app.world_reset = None;
                    request = Some(Request::WorldReset(action));
                }
                if let (Some(b), Some(request)) = (&backend, request) {
                    drop(pending.take());
                    pending = Some(Pending::start(b.clone(), request));
                    next_refresh = Instant::now() + Duration::from_secs(5);
                }
                continue;
            }
            if let Some(form) = &mut app.moderation {
                if let Some(a) = form.key(key.code) {
                    name_lookup = None;
                    if let Some(b) = &backend {
                        drop(pending.take());
                        let request = if a.command == "stats" {
                            app.clear_stats_error();
                            Request::PlayerStats {
                                server: a.server,
                                player: a.player,
                            }
                        } else {
                            app.failed = false;
                            app.show_detail(format!(
                                "Отправка: {} · {} · {}",
                                a.scope(),
                                a.command,
                                a.player
                            ));
                            let refresh = if app.restrictions.is_some() {
                                Some("restrictions".into())
                            } else if a.permanent_ban() {
                                app.membership_section().map(str::to_owned)
                            } else {
                                None
                            };
                            Request::Moderation(a, refresh)
                        };
                        pending = Some(Pending::start(b.clone(), request));
                        next_refresh = Instant::now() + Duration::from_secs(5);
                    }
                    app.moderation = None;
                }
                continue;
            }
            if let Some(form) = &mut app.invitation_form {
                if let Some(selection) = form.key(key.code) {
                    app.invitation_form = None;
                    match selection {
                        invitations::Selection::Copy(code) => {
                            #[cfg(windows)]
                            let status = {
                                clipboard_copy = Some(ClipboardCopy::start(code.clone()));
                                COPY_PENDING
                            };
                            #[cfg(not(windows))]
                            let status = clipboard_status(&code, clipboard_socket);
                            app.show_detail(format!("Ключ приглашения\n\n{code}\n\n{status}"));
                        }
                        invitations::Selection::Revoke(reference) => {
                            if let (Some(b), Some(server)) = (&backend, app.server()) {
                                let action = moderation::Action {
                                    server: server.to_owned(),
                                    command: "revoke-invite".into(),
                                    player: reference,
                                    duration: String::new(),
                                    reason: String::new(),
                                    profile: None,
                                };
                                drop(pending.take());
                                app.show_detail("Отзываем приглашение…".into());
                                pending = Some(Pending::start(
                                    b.clone(),
                                    Request::Moderation(action, Some("invites".into())),
                                ));
                                next_refresh = Instant::now() + Duration::from_secs(5);
                            }
                        }
                    }
                }
                continue;
            }
            let shortcut = shortcut_key(key.code);
            if let Some(selected) = app.range_picker {
                match key.code {
                    KeyCode::Up => app.range_picker = Some(selected.saturating_sub(1)),
                    KeyCode::Down => {
                        app.range_picker = Some((selected + 1).min(protocol::TPS_WINDOWS.len() - 1))
                    }
                    KeyCode::Enter => {
                        app.window_index = selected;
                        app.range_picker = None;
                        app.history = None;
                        app.history_failed = false;
                        if app.demo {
                            app.accept_history(Some(demo_history(app.window())));
                        } else {
                            request = Some(Request::Overview(
                                app.server().map(str::to_owned),
                                app.window(),
                            ));
                        }
                    }
                    _ => {}
                }
            } else if let Some(
                Confirmation::Invitation { approved }
                | Confirmation::Exit { approved }
                | Confirmation::Power { approved, .. },
            ) = app.confirm.as_mut()
            {
                match key.code {
                    KeyCode::Left => *approved = false,
                    KeyCode::Right => *approved = true,
                    KeyCode::Tab => *approved = !*approved,
                    KeyCode::Enter => {
                        let approved = *approved;
                        let confirmation = app.confirm.take();
                        if approved {
                            drop(pending.take());
                            app.failed = false;
                            match confirmation {
                                Some(Confirmation::Exit { .. }) => return Ok(()),
                                Some(Confirmation::Power { server, start, .. }) => {
                                    request = Some(Request::Console {
                                        server,
                                        command: if start { "server-start" } else { "server-stop" }
                                            .into(),
                                    });
                                }
                                Some(Confirmation::Invitation { .. }) => {
                                    app.show_detail("Создаётся приглашение…".into());
                                    request = Some(Request::Invite);
                                }
                                None => {}
                            }
                        }
                    }
                    _ => {}
                }
            } else if let Some(panel) = &mut app.game_console {
                if pending.as_ref().is_none_or(|work| work.overview)
                    && let Some(line) = panel.key(key.code)
                {
                    drop(pending.take());
                    request = Some(Request::GameCommand {
                        server: panel.server.clone(),
                        line,
                    });
                }
            } else if let Some(form) = &mut app.save_world {
                if let Some(server) = form.key(key.code) {
                    let command = form.command;
                    app.save_world = None;
                    app.failed = false;
                    if command == "save" {
                        app.show_detail(format!("Сохраняем мир · {server}"));
                    }
                    drop(pending.take());
                    request = Some(Request::Console {
                        server,
                        command: command.into(),
                    });
                }
            } else if let Some(panel) = &mut app.backups {
                if pending.as_ref().is_none_or(|work| work.overview)
                    && let Some(action) = panel.key(shortcut)
                {
                    drop(pending.take());
                    match action {
                        backup_panel::Input::Status => {
                            drop(background.take());
                            next_section_refresh = Instant::now();
                        }
                        backup_panel::Input::Refresh => {
                            request = Some(Request::Console {
                                server: panel.server.clone(),
                                command: "backups".into(),
                            })
                        }
                        backup_panel::Input::Create => {
                            request = Some(Request::Console {
                                server: panel.server.clone(),
                                command: "backup-create".into(),
                            })
                        }
                        backup_panel::Input::Download(_path) => {
                            #[cfg(not(windows))]
                            if let Some(socket) = clipboard_socket {
                                file_download::Download::start(
                                    &mut app.download,
                                    socket,
                                    "Резервная копия",
                                    &["backup", &panel.server, &_path],
                                );
                            }
                        }
                        backup_panel::Input::Copy(path) => {
                            #[cfg(windows)]
                            {
                                panel.notice(COPY_PENDING);
                                clipboard_copy = Some(ClipboardCopy::start(path));
                            }
                            #[cfg(not(windows))]
                            panel.notice(if let Some(socket) = clipboard_socket {
                                if backend::queue_backup_path(socket, &path).unwrap_or(false) {
                                    "Путь отправлен в буфер обмена."
                                } else {
                                    COPY_FAILED
                                }
                            } else {
                                clipboard_status(&path, None)
                            });
                        }
                    }
                }
            } else if let Some(panel) = &mut app.client_reports {
                if pending.as_ref().is_none_or(|work| work.overview)
                    && let Some(action) = panel.key(shortcut)
                {
                    drop(pending.take());
                    match action {
                        client_reports::Input::Refresh => request = Some(Request::ClientReports),
                        client_reports::Input::Export(id) => {
                            #[cfg(not(windows))]
                            if let Some(socket) = clipboard_socket {
                                file_download::Download::start(
                                    &mut app.download,
                                    socket,
                                    "Краш-отчёт",
                                    &["report", &id],
                                );
                            } else {
                                request = Some(Request::ExportClientReport(id));
                            }
                            #[cfg(windows)]
                            {
                                request = Some(Request::ExportClientReport(id));
                            }
                        }
                    }
                }
            } else if let Some(panel) = app.restrictions_panel() {
                let idle = pending.as_ref().is_none_or(|work| work.overview);
                match panel.key(key.code, shortcut, idle) {
                    Some(restrictions::Input::Refresh) => {
                        drop(pending.take());
                        request = Some(Request::Restrictions);
                    }
                    Some(restrictions::Input::Restore {
                        command,
                        player,
                        profile,
                    }) => {
                        app.moderation = app.server().map(|server| {
                            moderation::Form::for_profile(server.into(), command, player, profile)
                        });
                    }
                    None => {}
                }
            } else {
                #[cfg(windows)]
                let clipboard_idle = clipboard_copy.is_none();
                #[cfg(not(windows))]
                let clipboard_idle = true;
                match shortcut {
                    KeyCode::Enter if pending.is_none() && !app.server_view => {
                        app.open_server_view();
                    }
                    KeyCode::Char(c @ ('c' | 'o'))
                        if clipboard_idle
                            && pending.as_ref().is_none_or(|work| work.overview)
                            && !app.demo =>
                    {
                        if let Some(rows) = app.invitation_rows().filter(|rows| !rows.is_empty()) {
                            app.invitation_form = Some(invitations::Form::new(rows, c == 'o'));
                        }
                    }
                    KeyCode::Char('i')
                        if clipboard_idle
                            && pending.as_ref().is_none_or(|work| !work.mutating)
                            && !app.server_view
                            && !app.demo =>
                    {
                        app.confirm = Some(Confirmation::Invitation { approved: false });
                    }
                    KeyCode::Char(key @ ('a' | 'x'))
                        if app.server_view
                            && pending.as_ref().is_none_or(|work| !work.mutating)
                            && !app.demo =>
                    {
                        if let Some(server) = app.server() {
                            app.confirm = Some(Confirmation::Power {
                                server: server.into(),
                                start: key == 'a',
                                approved: false,
                            });
                        }
                    }
                    KeyCode::Char('w')
                        if app.server_view
                            && pending.as_ref().is_none_or(|work| !work.mutating)
                            && !app.demo =>
                    {
                        if let (Some(b), Some(server)) = (&backend, app.server()) {
                            drop(pending.take());
                            pending = Some(Pending::start(
                                b.clone(),
                                Request::WorldReset(world_reset::Request::inspect(
                                    server.to_owned(),
                                )),
                            ));
                            next_refresh = Instant::now() + Duration::from_secs(5);
                        }
                    }
                    KeyCode::Char('v')
                        if app.server_view
                            && pending.as_ref().is_none_or(|work| work.overview)
                            && !app.demo =>
                    {
                        app.open_game_console();
                    }
                    KeyCode::Char(c @ ('k' | 'b' | 'm' | 's'))
                        if !app.server_view
                            && pending.as_ref().is_none_or(|work| !work.mutating)
                            && !app.demo =>
                    {
                        app.moderation = app.server().map(|s| {
                            moderation::Form::new(
                                s.into(),
                                match c {
                                    'k' => "kick",
                                    'b' => "ban",
                                    's' => "stats",
                                    _ => "mute",
                                },
                            )
                        });
                        if let (Some(b), Some(form)) = (&backend, &mut app.moderation) {
                            form.start_name_lookup();
                            name_lookup = Some(Pending::start(
                                b.clone(),
                                Request::Console {
                                    server: form.action.server.clone(),
                                    command: "player-names".into(),
                                },
                            ));
                        }
                    }
                    KeyCode::PageUp => {
                        let page = app.command_page_mut();
                        page.scroll = page.scroll.saturating_sub(10);
                    }
                    KeyCode::PageDown => {
                        let page = app.command_page_mut();
                        page.scroll = page.scroll.saturating_add(10).min(8192);
                    }
                    KeyCode::Char('t') if pending.is_none() && app.server_view => {
                        app.range_picker = Some(app.window_index);
                    }
                    KeyCode::Left | KeyCode::Right if pending.is_none() => {
                        let len = app.overview.as_ref().map_or(0, |v| v.server_ids.len());
                        if len > 0 {
                            let previous = app.selected_server;
                            app.selected_server = (app.selected_server
                                + if key.code == KeyCode::Right {
                                    1
                                } else {
                                    len - 1
                                })
                                % len;
                            if previous != app.selected_server {
                                drop(background.take());
                                next_section_refresh = Instant::now();
                                if app.server_view {
                                    app.refresh_server_menu();
                                }
                            }
                            request = Some(Request::Overview(
                                app.server().map(str::to_owned),
                                app.window(),
                            ));
                        }
                    }
                    KeyCode::Char('r') => {
                        next_section_refresh = Instant::now();
                        request = Some(Request::Overview(
                            app.server().map(str::to_owned),
                            app.window(),
                        ))
                    }
                    KeyCode::Char('6')
                        if pending.as_ref().is_none_or(|work| work.overview)
                            && !app.server_view
                            && !app.demo =>
                    {
                        drop(pending.take());
                        app.client_reports =
                            Some(client_reports::Panel::new(reports.export_dir.is_some()));
                        request = Some(Request::ClientReports);
                    }
                    KeyCode::Char('7')
                        if !app.server_view && !app.demo && app.server().is_some() =>
                    {
                        app.show_section("mirrors".into(), "Проверяем зеркала…".into());
                        next_section_refresh = Instant::now();
                    }
                    KeyCode::Char(c @ ('1' | '2' | '3' | '4' | '5' | 'l'))
                        if (c == '5'
                            || (app.server_view && matches!(c, '2' | '3'))
                            || (!app.server_view && matches!(c, '1' | '4' | 'l')))
                            && pending.is_none()
                            && !app.demo =>
                    {
                        if c == '3' {
                            app.open_save_world();
                        } else if c == '5' && !app.server_view {
                            app.open_backup_servers();
                        } else if c == '4' {
                            request = Some(Request::Restrictions);
                        } else {
                            request = app.server().map(|s| Request::Console {
                                server: s.into(),
                                command: match c {
                                    '1' => "roster",
                                    '5' => "backups",
                                    'l' => "invites",
                                    _ => "tps",
                                }
                                .into(),
                            });
                        }
                    }
                    _ => {}
                }
            }
        }
        if Instant::now() >= next_section_refresh
            && background.is_none()
            && pending.is_none()
            && request.is_none()
            && let (Some(b), Some((server, command))) = (&backend, app.live_target())
        {
            next_section_refresh = Instant::now() + Duration::from_secs(5);
            background = Some(Pending::start(
                b.clone(),
                Request::Console {
                    server: server.into(),
                    command: command.into(),
                },
            ));
        }
        if Instant::now() >= next_refresh
            && pending.as_ref().is_some_and(|work| !work.overview)
            && background.is_none()
            && let Some(b) = &backend
        {
            next_refresh = Instant::now() + Duration::from_secs(5);
            background = Some(Pending::start(
                b.clone(),
                Request::Overview(app.server().map(str::to_owned), app.window()),
            ));
        }
        if request.is_none()
            && pending.is_none()
            && background.is_none()
            && Instant::now() >= next_refresh
        {
            request = Some(Request::Overview(
                app.server().map(str::to_owned),
                app.window(),
            ));
        }
        if pending.is_none()
            && let (Some(b), Some(request)) = (&backend, request)
        {
            if matches!(&request, Request::Console { .. })
                && background.as_ref().is_some_and(|work| !work.overview)
            {
                drop(background.take());
            }
            next_refresh = Instant::now() + Duration::from_secs(5);
            pending = Some(Pending::start(b.clone(), request));
            app.loading = true;
        }
    }
}

fn request_error(error: &str, work: &Pending, reports: &wipe_report::Destination) -> String {
    if let Some(step) = work.reset_step {
        let path = reports.save(&format!("Step: {step}\n{error}"));
        format!("{error}\n\n{path}")
    } else {
        error.to_owned()
    }
}

#[cfg(not(windows))]
fn clipboard_status(code: &str, socket: Option<&std::path::Path>) -> &'static str {
    if let Some(socket) = socket {
        return if backend::queue_clipboard(socket, code).unwrap_or(false) {
            "Код отправлен в буфер обмена."
        } else {
            COPY_FAILED
        };
    }
    if crossterm::execute!(
        io::stdout(),
        crossterm::clipboard::CopyToClipboard::to_clipboard_from(code),
    )
    .is_ok()
    {
        return "Запрос копирования отправлен терминалу.";
    }
    COPY_FAILED
}

fn demo_history(window: protocol::TpsWindow) -> Result<protocol::TpsHistory, String> {
    let mut value: serde_json::Value =
        serde_json::from_slice(include_bytes!("../fixtures/tps-history.json"))
            .map_err(|_| "Неверные демо-данные")?;
    value["end"] = window.seconds.into();
    value["step"] = window.step.into();
    for (i, point) in value["points"]
        .as_array_mut()
        .ok_or("Нет демо-точек")?
        .iter_mut()
        .enumerate()
    {
        point["timestamp"] = (i as u64 * u64::from(window.step)).into();
    }
    protocol::TpsHistory::parse(
        &serde_json::to_vec(&value).map_err(|_| "Ошибка демо JSON")?,
        "dj2",
        window,
    )
}

// Treat Russian keyboard positions as shortcuts only. Text fields keep the typed character.
fn shortcut_key(code: KeyCode) -> KeyCode {
    let KeyCode::Char(character) = code else {
        return code;
    };
    let character = character.to_lowercase().next().unwrap_or(character);
    let mapped = match character {
        'ц' => 'w',
        'к' => 'r',
        'е' => 't',
        'ш' => 'i',
        'л' => 'k',
        'и' => 'b',
        'ь' => 'm',
        'м' => 'v',
        'г' => 'u',
        'т' => 'n',
        'а' => 'f',
        'д' => 'l',
        'щ' => 'o',
        'с' => 'c',
        'ы' => 's',
        _ => character,
    };
    KeyCode::Char(mapped)
}

fn snapshot(app: &mut App, path: PathBuf) -> Result<(), String> {
    let mut terminal =
        Terminal::new(TestBackend::new(120, 38)).map_err(|_| "Ошибка test backend")?;
    terminal
        .draw(|f| ui::draw(f, app))
        .map_err(|_| "Ошибка отрисовки")?;
    let buffer = terminal.backend().buffer();
    let mut svg = String::from(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"1440\" height=\"912\" viewBox=\"0 0 1440 912\"><rect width=\"1440\" height=\"912\" fill=\"#0c1015\"/><g font-family=\"DejaVu Sans Mono,Consolas,monospace\" font-size=\"19\">",
    );
    for y in 0..38 {
        for x in 0..120 {
            let cell = &buffer[(x, y)];
            let bg = color(cell.bg, "#0c1015");
            let fg = color(cell.fg, "#dae2eb");
            if cell.symbol() == "▀" {
                // Block cells have exact half-row geometry; text fonts can add seams.
                svg.push_str(&format!("<rect x=\"{}\" y=\"{}\" width=\"12\" height=\"24\" fill=\"{}\"/><rect data-cell=\"upper-half\" x=\"{}\" y=\"{}\" width=\"12\" height=\"12\" fill=\"{}\"/>", x*12, y*24, bg, x*12, y*24, fg));
                continue;
            }
            let text = cell
                .symbol()
                .replace('&', "&amp;")
                .replace('<', "&lt;")
                .replace('>', "&gt;");
            svg.push_str(&format!("<rect x=\"{}\" y=\"{}\" width=\"12\" height=\"24\" fill=\"{}\"/><text x=\"{}\" y=\"{}\" fill=\"{}\">{}</text>", x*12, y*24, bg, x*12, y*24+19, fg, text));
        }
    }
    svg.push_str("</g></svg>");
    std::fs::write(path, svg).map_err(|_| "Не удалось сохранить SVG".into())
}

fn color(c: ratatui::style::Color, fallback: &str) -> String {
    match c {
        ratatui::style::Color::Rgb(r, g, b) => format!("#{r:02x}{g:02x}{b:02x}"),
        _ => fallback.into(),
    }
}

#[cfg(test)]
mod tests;
