use crate::protocol::{
    ConsoleResult, InvitationEntry, Overview, TPS_WINDOWS, TpsHistory, TpsWindow,
};
use crate::save_world;
use ratatui::{
    Frame,
    layout::{Constraint, Direction, Layout, Rect},
    style::{Color, Modifier, Style},
    text::{Line, Span, Text},
    widgets::{Block, Borders, Clear, Paragraph, Wrap},
};
use std::{
    collections::{HashMap, VecDeque},
    time::{Duration, Instant},
};

pub const BG: Color = Color::Rgb(12, 16, 21);
const PANEL: Color = Color::Rgb(18, 24, 31);
const TEXT: Color = Color::Rgb(218, 226, 235);
const MUTED: Color = Color::Rgb(139, 155, 172);
const ACCENT: Color = Color::Rgb(114, 205, 220);
const WARN: Color = Color::Rgb(237, 184, 104);
const ERROR: Color = Color::Rgb(235, 114, 119);
const STATS_ERROR_DURATION: Duration = Duration::from_secs(5);
pub const ROSTER_UNAVAILABLE: &str = "Игроки проекта\n\nСписок игроков временно недоступен.";
const MAIN_MENU: &str = "1  Игроки проекта\n4  Ограничения игроков\n5  Резервные копии\n6  Краш-отчёты игроков\n7  Зеркала CDN\n\nk  Кик   b  Бан   m  Выдать мут\ns  Статистика игрока\ni  Выдать приглашение\nl  Активные приглашения\n\n←/→  Выбрать сервер   Enter  Открыть";

const SERVER_MENU: &str = "2  TPS по мирам\n3  Сохранить мир\n5  Резервные копии\nv  Командная строка\nw  Вайп мира\na  Запустить сервер\nx  Остановить с бэкапом\nt  Период истории TPS\n\nEsc  К проекту";
const NATIVE_MENU: &str = "2  TPS сервера\n3  Сохранить мир\n5  Резервные копии\nw  Вайп мира\na  Запустить сервер\nx  Остановить с бэкапом\nt  Период истории TPS\n\nEsc  К проекту";

pub enum Confirmation {
    Invitation {
        approved: bool,
    },
    Exit {
        approved: bool,
    },
    Power {
        server: String,
        start: bool,
        approved: bool,
    },
}

pub struct CommandPage {
    pub message: String,
    pub scroll: u16,
    forge_tps: Option<Vec<Line<'static>>>,
    invitations: Option<Vec<InvitationEntry>>,
}

impl CommandPage {
    fn new(message: String) -> Self {
        Self {
            message,
            scroll: 0,
            forge_tps: None,
            invitations: None,
        }
    }
}

pub struct App {
    pub overview: Option<Overview>,
    pub selected_server: usize,
    pub server_view: bool,
    menu: CommandPage,
    section: Option<(String, CommandPage)>,
    detail: Option<CommandPage>,
    pub loading: bool,
    pub activity: Option<&'static str>,
    pub failed: bool,
    pub refreshed: Option<Instant>,
    pub demo: bool,
    pub confirm: Option<Confirmation>,
    pub save_world: Option<save_world::Form>,
    pub game_console: Option<crate::game_console::Panel>,
    console_histories: HashMap<String, VecDeque<String>>,
    pub moderation: Option<crate::moderation::Form>,
    pub invitation_form: Option<crate::invitations::Form>,
    pub restrictions: Option<crate::restrictions::Panel>,
    pub world_reset: Option<crate::world_reset::Form>,
    pub client_reports: Option<crate::client_reports::Panel>,
    pub backups: Option<crate::backup_panel::Panel>,
    #[cfg(not(windows))]
    pub download: Option<crate::file_download::Download>,
    pub resetting: Option<&'static str>,
    pub reset_progress: Option<crate::world_reset::Progress>,
    animation_start: Instant,
    pub history: Option<TpsHistory>,
    pub history_failed: bool,
    pub branding_header: bool,
    pub window_index: usize,
    pub range_picker: Option<usize>,
    stats_error: Option<(String, Instant)>,
}

impl App {
    pub fn new(demo: bool) -> Self {
        Self {
            overview: None,
            selected_server: 0,
            server_view: false,
            menu: CommandPage::new(MAIN_MENU.into()),
            section: None,
            detail: None,
            loading: false,
            activity: None,
            failed: false,
            refreshed: None,
            demo,
            confirm: None,
            save_world: None,
            game_console: None,
            console_histories: HashMap::new(),
            moderation: None,
            invitation_form: None,
            restrictions: None,
            world_reset: None,
            client_reports: None,
            backups: None,
            #[cfg(not(windows))]
            download: None,
            resetting: None,
            reset_progress: None,
            animation_start: Instant::now(),
            history: None,
            history_failed: false,
            branding_header: false,
            window_index: 0,
            range_picker: None,
            stats_error: None,
        }
    }

    pub fn set_menu_message(&mut self, message: String) {
        self.menu = CommandPage::new(message);
    }

    pub fn show_section(&mut self, command: String, message: String) {
        self.section = Some((command, CommandPage::new(message)));
        self.restrictions = None;
        self.detail = None;
        self.clear_stats_error();
    }

    pub fn show_invitations(&mut self, rows: Option<Vec<InvitationEntry>>) {
        use std::fmt::Write;
        let mut message = "Активные приглашения\n".to_owned();
        match &rows {
            Some(rows) if rows.is_empty() => message.push_str("\nАктивных приглашений нет."),
            Some(rows) => {
                message.push_str("c — скопировать · o — отозвать · l — обновить\n\n");
                for (index, row) in rows.iter().enumerate() {
                    let _ = writeln!(message, "{:>4}  {}   {}", index + 1, row.code, row.date);
                }
            }
            None => message.push_str("\nСписок недоступен. Нажмите l, чтобы обновить."),
        }
        self.show_section("invites".into(), message);
        self.command_page_mut().invitations = rows;
    }

    pub fn invitation_rows(&self) -> Option<&[InvitationEntry]> {
        if self.detail.is_some() {
            return None;
        }
        self.section.as_ref()?.1.invitations.as_deref()
    }

    pub fn show_restrictions(&mut self, snapshot: Option<crate::restrictions::Snapshot>) {
        self.section = None;
        self.detail = None;
        self.clear_stats_error();
        self.restrictions.get_or_insert_default().update(snapshot);
    }

    pub fn restrictions_panel(&mut self) -> Option<&mut crate::restrictions::Panel> {
        if self.detail.is_some() {
            None
        } else {
            self.restrictions.as_mut()
        }
    }

    pub fn show_forge_tps(&mut self, server: &str, output: &str) {
        self.show_section("tps".into(), format!("TPS · {server}\n\n{output}"));
        self.command_page_mut().forge_tps = forge_tps_lines(server, output);
    }

    fn spinner(&self) -> char {
        const FRAMES: [char; 4] = ['|', '/', '-', '\\'];
        let frame = (self.animation_start.elapsed().as_millis() / 100) % FRAMES.len() as u128;
        FRAMES[frame as usize]
    }

    pub fn membership_section(&self) -> Option<&str> {
        let (command, _) = self.section.as_ref()?;
        matches!(command.as_str(), "roster" | "permanent-bans").then_some(command)
    }

    pub fn live_section(&self) -> Option<&'static str> {
        if let Some(panel) = &self.backups {
            return panel.showing_status().then_some("backup-status");
        }
        if self.detail.is_some() {
            return None;
        }
        match self.section.as_ref()?.0.as_str() {
            "roster" => Some("roster"),
            "mirrors" => Some("mirrors"),
            _ => None,
        }
    }

    /// The project backup picker can target a different server than the overview.
    pub fn live_target(&self) -> Option<(&str, &'static str)> {
        let command = self.live_section()?;
        let server = self
            .backups
            .as_ref()
            .map(|panel| panel.server.as_str())
            .or_else(|| self.server())?;
        Some((server, command))
    }

    /// Discard stale status text when the background read fails.
    pub fn section_unavailable(&mut self) {
        match self.live_section() {
            Some("backup-status") => self.refresh_section(
                "backup-status",
                "Состояние резервных копий недоступно.".into(),
            ),
            Some("mirrors") => {
                self.refresh_section("mirrors", "Состояние зеркал недоступно.".into())
            }
            _ => {}
        }
    }

    pub fn accept_section_refresh(&mut self, value: ConsoleResult) {
        let command = value.command.as_str();
        if self.live_target() != Some((value.server_id.as_str(), command)) {
            return;
        }
        let message = match command {
            "roster" => value
                .membership_message()
                .unwrap_or_else(|| ROSTER_UNAVAILABLE.into()),
            "backup-status" | "mirrors" if value.ok && !value.output.trim().is_empty() => {
                value.output
            }
            "backup-status" | "mirrors" => return self.section_unavailable(),
            _ => return,
        };
        self.refresh_section(command, message);
    }

    pub fn refresh_section(&mut self, command: &str, message: String) {
        if command == "backup-status"
            && let Some(panel) = &mut self.backups
        {
            return panel.update_status(message);
        }
        if let Some((current, page)) = &mut self.section
            && current == command
        {
            page.scroll = page
                .scroll
                .min(message.lines().count().saturating_sub(1) as u16);
            page.message = message;
        }
    }

    pub fn show_detail(&mut self, message: String) {
        self.detail = Some(CommandPage::new(message));
        self.clear_stats_error();
    }

    pub fn open_save_world(&mut self) {
        let servers = self
            .overview
            .as_ref()
            .map_or(&[][..], |overview| overview.server_ids.as_slice());
        if servers.is_empty() {
            self.failed = true;
            self.show_detail("Список серверов недоступен.".into());
        } else {
            let selected = self.server().map(str::to_owned);
            self.save_world = Some(save_world::Form::new(
                selected
                    .as_ref()
                    .map(std::slice::from_ref)
                    .unwrap_or(servers),
            ));
        }
    }

    pub fn open_backup_servers(&mut self) {
        if let Some(overview) = &self.overview {
            self.save_world = Some(save_world::Form::backups(&overview.server_ids));
        }
    }

    pub fn command_page(&self) -> &CommandPage {
        self.detail
            .as_ref()
            .or(self.section.as_ref().map(|(_, page)| page))
            .unwrap_or(&self.menu)
    }

    pub fn command_page_mut(&mut self) -> &mut CommandPage {
        self.detail
            .as_mut()
            .or(self.section.as_mut().map(|(_, page)| page))
            .unwrap_or(&mut self.menu)
    }

    /// Open the selected Forge server's console with its own session history.
    pub fn open_game_console(&mut self) {
        if let Some(server) = self
            .server()
            .filter(|s| !matches!(*s, "horizon" | "pumpkin"))
            .map(str::to_owned)
        {
            let history = self.console_histories.remove(&server).unwrap_or_default();
            self.game_console = Some(crate::game_console::Panel::new(server, history));
        }
    }

    pub fn dismiss_dialog(&mut self) -> bool {
        if let Some(panel) = &mut self.game_console {
            if !panel.dismiss() {
                self.console_histories
                    .insert(panel.server.clone(), std::mem::take(&mut panel.history));
                self.game_console = None;
            }
            return true;
        }
        if let Some(panel) = &mut self.backups {
            if !panel.dismiss() {
                self.backups = None;
            }
            return true;
        }
        if let Some(form) = &mut self.world_reset {
            if !form.dismiss_confirmation() {
                self.world_reset = None;
            }
            return true;
        }
        if let Some(form) = &mut self.moderation {
            if !form.dismiss_confirmation() {
                self.moderation = None;
            }
            return true;
        }
        if let Some(form) = &mut self.invitation_form {
            if !form.dismiss_confirmation() {
                self.invitation_form = None;
            }
            return true;
        }
        self.confirm.take().is_some()
            || self.save_world.take().is_some()
            || self.range_picker.take().is_some()
            || self
                .restrictions_panel()
                .is_some_and(crate::restrictions::Panel::cancel_search)
    }

    pub fn back_or_confirm_exit(&mut self) {
        self.clear_stats_error();
        if self.detail.take().is_none()
            && self.section.take().is_none()
            && self.restrictions.take().is_none()
        {
            if self.server_view {
                self.server_view = false;
                self.set_menu_message(MAIN_MENU.into());
            } else {
                self.confirm = Some(Confirmation::Exit { approved: false });
            }
        }
    }

    pub fn open_server_view(&mut self) {
        if self.at_menu() && self.server().is_some() {
            self.server_view = true;
            self.refresh_server_menu();
        }
    }

    pub fn refresh_server_menu(&mut self) {
        let menu = if matches!(self.server(), Some("pumpkin" | "horizon")) {
            NATIVE_MENU
        } else {
            SERVER_MENU
        };
        self.set_menu_message(menu.into());
    }

    fn at_menu(&self) -> bool {
        self.section.is_none()
            && self.restrictions.is_none()
            && self.detail.is_none()
            && self.confirm.is_none()
            && self.save_world.is_none()
            && self.game_console.is_none()
            && self.range_picker.is_none()
            && self.moderation.is_none()
            && self.invitation_form.is_none()
            && self.world_reset.is_none()
            && self.client_reports.is_none()
            && self.backups.is_none()
    }

    pub fn server(&self) -> Option<&str> {
        self.overview
            .as_ref()?
            .server_ids
            .get(self.selected_server)
            .map(String::as_str)
    }
    pub fn window(&self) -> TpsWindow {
        TPS_WINDOWS[self.window_index]
    }
    pub fn accept(&mut self, value: Overview) {
        let selected = self.server().or(value.selected_server.as_deref());
        self.selected_server = selected
            .and_then(|s| value.server_ids.iter().position(|v| v == s))
            .unwrap_or(0);
        self.overview = Some(value);
        self.refreshed = Some(Instant::now());
        self.failed = false;
    }

    pub fn accept_history(&mut self, result: Option<Result<TpsHistory, String>>) {
        if self
            .history
            .as_ref()
            .is_some_and(|h| Some(h.server_id.as_str()) != self.server())
        {
            self.history = None;
        }
        match result {
            Some(Ok(history))
                if Some(history.server_id.as_str()) == self.server()
                    && history.step == self.window().step =>
            {
                self.history = Some(history);
                self.history_failed = false;
            }
            _ => self.history_failed = true,
        }
    }

    pub fn clear_stats_error(&mut self) {
        self.stats_error = None;
    }

    pub fn finish_player_stats(&mut self, result: Result<String, String>, now: Instant) {
        match result {
            Ok(card) => self.show_detail(card),
            Err(message) => self.stats_error = Some((message, now + STATS_ERROR_DURATION)),
        }
    }

    fn stats_error(&mut self, now: Instant) -> Option<&str> {
        let _ = self.stats_error.take_if(|(_, expires)| now >= *expires);
        self.stats_error
            .as_ref()
            .map(|(message, _)| message.as_str())
    }
}

fn block(title: &str) -> Block<'_> {
    Block::default()
        .borders(Borders::ALL)
        .title(title)
        .border_style(Style::default().fg(Color::Rgb(48, 62, 76)))
        .style(Style::default().bg(PANEL))
}

pub fn draw(frame: &mut Frame, app: &mut App) {
    let area = frame.area();
    frame.render_widget(
        Block::default().style(Style::default().bg(BG).fg(TEXT)),
        area,
    );
    if area.width < 84 || area.height < 28 {
        let hint = if let Some(Confirmation::Exit { approved }) = app.confirm {
            exit_prompt(approved)
        } else {
            "OmkalityCraft · Owner\nНужно окно от 84 × 28. Увеличьте терминал.\nEsc — назад или выход".into()
        };
        frame.render_widget(
            Paragraph::new(hint)
                .style(Style::default().fg(TEXT))
                .wrap(Wrap { trim: false }),
            area,
        );
        return;
    }
    #[cfg(not(windows))]
    let download = app
        .download
        .as_ref()
        .and_then(|work| work.line(app.spinner()));
    #[cfg(windows)]
    let download: Option<(String, bool)> = None;
    let rows = Layout::default()
        .direction(Direction::Vertical)
        .constraints([
            Constraint::Length(10),
            Constraint::Min(14),
            Constraint::Length(3 + u16::from(download.is_some())),
        ])
        .split(area);
    let top = if app.branding_header && area.height >= 34 {
        let columns =
            Layout::horizontal([Constraint::Length(20), Constraint::Min(1)]).split(rows[0]);
        frame.render_widget(block(""), columns[0]);
        crate::branding::draw(frame, Rect::new(columns[0].x + 2, columns[0].y + 1, 16, 8));
        columns[1]
    } else {
        rows[0]
    };
    let top = Layout::vertical([Constraint::Length(3), Constraint::Length(7)]).split(top);
    let mode = if app.demo {
        "ДЕМО · команды отключены"
    } else {
        "OWNER"
    };
    frame.render_widget(
        Paragraph::new(Line::from(vec![
            Span::styled(
                " OMKALITYCRAFT ",
                Style::default().fg(ACCENT).add_modifier(Modifier::BOLD),
            ),
            Span::raw(" /  "),
            Span::styled(mode, Style::default().fg(WARN)),
        ]))
        .block(block(" owner terminal · 0.1 ")),
        top[0],
    );
    let metrics =
        Layout::horizontal([Constraint::Percentage(50), Constraint::Percentage(50)]).split(top[1]);
    render_metrics(
        frame,
        app,
        metrics[0],
        " VPS / Docker host ",
        &[
            ("host_cpu", "CPU", "%"),
            ("host_ram", "RAM", "%"),
            ("host_disk", "Диск проекта", "%"),
        ],
    );
    if app.server_view {
        render_metrics(
            frame,
            app,
            metrics[1],
            " Minecraft ",
            &[
                ("game_tps", "TPS", "/ 20"),
                ("game_mspt", "Средний тик", "мс"),
                ("game_players", "Игроки", ""),
            ],
        );
    } else {
        render_project_metrics(frame, app, metrics[1]);
    }
    let body =
        Layout::horizontal([Constraint::Percentage(48), Constraint::Percentage(52)]).split(rows[1]);
    let left = Layout::vertical([Constraint::Length(3), Constraint::Min(1)]).split(body[0]);
    let servers = app
        .overview
        .as_ref()
        .map(|v| {
            v.server_ids
                .iter()
                .enumerate()
                .map(|(i, s)| {
                    if i == app.selected_server {
                        format!("[ {s} ]")
                    } else {
                        format!("  {s}  ")
                    }
                })
                .collect::<Vec<_>>()
                .join(" ")
        })
        .unwrap_or_else(|| "Загрузка конфигурации…".into());
    frame.render_widget(
        Paragraph::new(servers)
            .style(Style::default().fg(ACCENT))
            .block(block(" Серверы · ← → ")),
        left[0],
    );
    if app.server_view {
        render_tps(frame, app, left[1]);
    } else {
        render_project_operations(frame, app, left[1]);
    }
    render_commands(frame, body[1], app);
    if app.live_section() == Some("mirrors") {
        let popup = Rect::new((area.width - 64) / 2, (area.height - 17) / 2, 64, 17);
        frame.render_widget(Clear, popup);
        let message = &app.command_page().message;
        let lines = message
            .lines()
            .map(|line| {
                let tone = if line.contains(" · Доступно") {
                    crate::tps_grid::color(20.0)
                } else if line.ends_with(" · Недоступно") || line.ends_with(" · Нет ответа")
                {
                    ERROR
                } else {
                    TEXT
                };
                Line::styled(format!(" {line}"), Style::default().fg(tone))
            })
            .chain([
                Line::raw(""),
                Line::raw(" Обновление каждые 5 с · Esc закрыть"),
            ])
            .collect::<Vec<_>>();
        frame.render_widget(Paragraph::new(lines).block(block(" Зеркала CDN ")), popup);
    }
    let age = app.refreshed.map(|t| t.elapsed().as_secs());
    let status = if app.loading {
        format!(
            "{}... {}",
            app.activity.unwrap_or("Запрос выполняется"),
            app.spinner()
        )
    } else if app.failed {
        "Ошибка · показания могут быть устаревшими".into()
    } else {
        age.map(|a| {
            format!(
                "Обновлено {a} с назад{}",
                if a > 20 { " · устарело" } else { "" }
            )
        })
        .unwrap_or_else(|| "Данных пока нет".into())
    };
    let back_hint = if app.at_menu() && !app.server_view && app.resetting.is_none() {
        "Esc выход"
    } else {
        "Esc назад"
    };
    let footer_text = if app.live_section() == Some("backup-status") {
        format!(" ↑/↓ или PgUp/PgDn листать   r обновить   s/Esc к ZIP  |  Обзор: {status}")
    } else {
        format!(" r обновить   ← → сервер   Enter открыть   {back_hint}  |  {status}")
    };
    let mut footer = vec![Line::styled(
        footer_text,
        Style::default().fg(if app.loading {
            ACCENT
        } else if app.failed || age.is_some_and(|a| a > 20) {
            WARN
        } else {
            MUTED
        }),
    )];
    if let Some((label, failed)) = download {
        footer.push(Line::styled(
            format!(" {label}"),
            Style::default().fg(if failed { WARN } else { ACCENT }),
        ));
    }
    frame.render_widget(
        Paragraph::new(footer).block(block(" просмотр обновляется каждые 5 с ")),
        rows[2],
    );
    if let Some(selected) = app.range_picker {
        let popup = Rect::new((area.width - 44) / 2, (area.height - 10) / 2, 44, 10);
        frame.render_widget(Clear, popup);
        let mut lines = vec![Line::from(" За последнее время:"), Line::from("")];
        for (i, window) in TPS_WINDOWS.iter().enumerate() {
            lines.push(Line::styled(
                format!(
                    " {} {}",
                    if selected == i { "›" } else { " " },
                    window.label
                ),
                Style::default().fg(if selected == i { ACCENT } else { TEXT }),
            ));
        }
        lines.extend([
            Line::from(""),
            Line::from(" ↑/↓ выбор · Enter применить · Esc отмена"),
        ]);
        frame.render_widget(
            Paragraph::new(lines).block(block(" Период графика TPS ")),
            popup,
        );
    }
    if let Some(form) = &app.moderation {
        form.draw(frame);
    }
    if let Some(form) = &app.invitation_form {
        form.draw(frame);
    }
    if let Some(form) = &app.world_reset {
        form.draw(frame);
    }
    if let Some(form) = &mut app.save_world {
        form.draw(frame);
    }
    if let Some(panel) = &mut app.game_console {
        panel.draw(frame);
    }
    if let Some(panel) = &app.client_reports {
        panel.draw(frame, app.loading);
    }
    if let Some(confirmation) = &app.confirm {
        let w = area.width.min(72);
        let popup = Rect::new((area.width - w) / 2, area.height / 2 - 4, w, 8);
        frame.render_widget(Clear, popup);
        let (title, text) = match confirmation {
            Confirmation::Invitation { approved } => (
                " Приглашение в проект ",
                format!(
                    "Создать один одноразовый ключ регистрации?\n\n{}\n\n←/→ выбор · Enter подтвердить · Esc отменить",
                    if *approved {
                        "  Нет      › Да"
                    } else {
                        "› Нет        Да"
                    },
                ),
            ),
            Confirmation::Exit { approved } => (" Выход из TUI ", exit_prompt(*approved)),
            Confirmation::Power {
                server,
                start,
                approved,
            } => (
                " Управление сервером ",
                format!(
                    "{} {server}?\n\n{}\n\n←/→ выбор · Enter подтвердить · Esc отменить",
                    if *start {
                        "Запустить"
                    } else {
                        "Создать копию и остановить"
                    },
                    if *approved {
                        "  Нет      › Да"
                    } else {
                        "› Нет        Да"
                    },
                ),
            ),
        };
        frame.render_widget(
            Paragraph::new(text)
                .style(Style::default().fg(WARN))
                .block(block(title)),
            popup,
        );
    }
}

fn exit_prompt(approved: bool) -> String {
    let choice = if approved {
        "  Нет      › Да"
    } else {
        "› Нет        Да"
    };
    format!("Закрыть админку?\n\n{choice}\n\n←/→ выбор · Enter подтвердить · Esc отменить")
}

fn render_commands(frame: &mut Frame, area: Rect, app: &mut App) {
    let panel = block(if app.server_view {
        " Команды сервера "
    } else {
        " Управление проектом "
    });
    let mut content = panel.inner(area);
    frame.render_widget(panel, area);
    if let Some(backups) = &mut app.backups {
        backups.draw(frame, content);
        return;
    }
    if app.resetting.is_none()
        && let Some(restrictions) = app.restrictions_panel()
    {
        restrictions.draw(frame, content);
        return;
    }
    if let Some(error) = app.stats_error(Instant::now()) {
        let rows = Layout::vertical([Constraint::Min(1), Constraint::Length(2)]).split(content);
        content = rows[0];
        frame.render_widget(
            Paragraph::new(format!("Ошибка · {error}"))
                .style(Style::default().fg(ERROR))
                .wrap(Wrap { trim: true }),
            rows[1],
        );
    }
    let page = if app.live_section() == Some("mirrors") {
        &app.menu
    } else {
        app.command_page()
    };
    let (message, scroll) = if let Some(step) = app.resetting {
        let label = match step {
            "run" => "Вайп мира",
            "prepare" => "Подготовка мира и резервной копии",
            "apply" => "Установка нового мира",
            _ => "Запуск и проверка сервера",
        };
        let operation = app.reset_progress.as_ref().map_or_else(
            || label.to_owned(),
            |progress| format!("{}\n{}", progress.world, progress.label().unwrap_or(label)),
        );
        (
            Paragraph::new(Text::styled(
                format!("{operation}... {}", app.spinner()),
                Style::default().fg(ACCENT),
            )),
            0,
        )
    } else if let Some(lines) = &page.forge_tps {
        (Paragraph::new(lines.clone()), page.scroll)
    } else {
        (Paragraph::new(page.message.as_str()), page.scroll)
    };
    frame.render_widget(
        message
            .scroll((scroll, 0))
            .style(Style::default().fg(if app.failed { WARN } else { TEXT }))
            .wrap(Wrap { trim: false }),
        content,
    );
}

fn forge_tps_lines(server: &str, output: &str) -> Option<Vec<Line<'static>>> {
    let mut readings = Vec::new();
    let mut other = Vec::new();
    for mut line in output.lines().map(str::trim).filter(|s| !s.is_empty()) {
        while !line.is_empty() {
            let Some((name, tick, tps, rest)) = forge_reading(line) else {
                other.push(line.to_owned());
                break;
            };
            readings.push((name, tick, tps));
            line = rest.trim();
        }
    }
    if readings.is_empty() {
        return None;
    }
    let mut lines = vec![
        Line::styled(format!("TPS · {server}"), Style::default().fg(ACCENT)),
        Line::default(),
        Line::styled(
            format!("{:<28} {:>8} {:>8}", "Измерение", "Тик, мс", "TPS"),
            Style::default().fg(MUTED),
        ),
        Line::styled(
            "──────────────────────────── ──────── ────────",
            Style::default().fg(MUTED),
        ),
    ];
    readings.sort_by_key(|(name, _, _)| *name != "Overall");
    for (index, (name, tick, tps)) in readings.into_iter().enumerate() {
        let overall = name == "Overall";
        let title = if overall {
            "Весь сервер"
        } else {
            name.trim_start_matches("Dim ").trim_start()
        };
        let mut label: String = title.chars().take(28).collect();
        if label != title {
            label.pop();
            label.push('…');
        }
        let background = if index % 2 == 0 { PANEL } else { BG };
        lines.push(
            Line::from(vec![
                Span::styled(
                    format!("{label:<28}"),
                    Style::default().fg(if overall { ACCENT } else { TEXT }),
                ),
                Span::styled(format!(" {tick:>8.2} "), Style::default().fg(MUTED)),
                Span::styled(
                    format!("{tps:>8.2}"),
                    Style::default().fg(crate::tps_grid::color(tps)),
                ),
            ])
            .style(Style::default().bg(background)),
        );
    }
    if !other.is_empty() {
        lines.push(Line::default());
        lines.extend(other.into_iter().map(Line::raw));
    }
    Some(lines)
}

fn forge_reading(line: &str) -> Option<(&str, f64, f64, &str)> {
    let (name, values) = line.split_once(": Mean tick time:")?;
    let name = name.trim();
    if name != "Overall" && !name.starts_with("Dim ") {
        return None;
    }
    let (tick, rest) = values.split_once(" ms. Mean TPS:")?;
    let rest = rest.trim_start();
    let end = rest
        .find(|c: char| !c.is_ascii_digit() && !matches!(c, '.' | ','))
        .unwrap_or(rest.len());
    let parse = |text: &str| {
        text.trim()
            .replace(',', ".")
            .parse::<f64>()
            .ok()
            .filter(|v| v.is_finite() && *v >= 0.0)
    };
    Some((name, parse(tick)?, parse(&rest[..end])?, &rest[end..]))
}

fn render_tps(frame: &mut Frame, app: &App, area: Rect) {
    let history = app
        .history
        .as_ref()
        .filter(|h| Some(h.server_id.as_str()) == app.server() && h.step == app.window().step);
    let stale = app.history_failed
        || app.failed
        || app.refreshed.is_some_and(|t| t.elapsed().as_secs() > 20);
    let title = format!(
        " TPS · {} · за {}{} ",
        app.server().unwrap_or("сервер"),
        app.window().label,
        if stale { " · устарело" } else { "" }
    );
    let note = match history {
        Some(h) if h.state == "disabled" => "Мониторинг не подключён".into(),
        Some(h) if h.state == "missing" => "За этот период нет измерений".into(),
        Some(h) => {
            let min = h
                .points
                .iter()
                .filter_map(|point| point.tps)
                .reduce(f64::min);
            min.map(|value| format!("Минимум за период: {value:.1} TPS"))
                .unwrap_or_else(|| "За этот период нет измерений".into())
        }
        None => "История TPS пока недоступна".into(),
    };
    let rows = Layout::vertical([
        Constraint::Min(1),
        Constraint::Length(1),
        Constraint::Length(1),
    ])
    .split(area);
    let border = block(&title);
    let inner = border.inner(rows[0]);
    frame.render_widget(border, rows[0]);
    crate::tps_grid::draw(frame, history, inner, app.window(), stale);
    frame.render_widget(
        Paragraph::new(crate::tps_grid::legend(stale)).style(Style::default().bg(BG)),
        rows[1],
    );
    frame.render_widget(
        Paragraph::new(note).style(Style::default().fg(if stale { WARN } else { MUTED }).bg(BG)),
        rows[2],
    );
}

fn player_total(online: String, slots: Option<&u32>) -> String {
    if let Some(slots) = slots {
        format!("{online} / {slots}")
    } else {
        online
    }
}

fn render_project_metrics(frame: &mut Frame, app: &App, area: Rect) {
    let Some(overview) = &app.overview else {
        frame.render_widget(
            Paragraph::new("Загрузка показаний…").block(block(" Серверы проекта ")),
            area,
        );
        return;
    };
    let rows = overview
        .server_ids
        .iter()
        .map(|server| {
            let metrics = overview
                .game_servers
                .iter()
                .find(|game| game.server_id == *server)
                .map(|game| game.metrics.as_slice())
                .or_else(|| {
                    (overview.selected_server.as_ref() == Some(server))
                        .then_some(overview.metrics.as_slice())
                })
                .unwrap_or_default();
            let value = |key| {
                metrics
                    .iter()
                    .find(|metric| metric.key == key)
                    .and_then(|metric| metric.value)
            };
            let tps = value("game_tps").map_or("—".to_owned(), |value| format!("{value:.1}"));
            let tick = value("game_mspt").map_or("—".to_owned(), |value| format!("{value:.1}"));
            let online =
                value("game_players").map_or("—".to_owned(), |value| format!("{value:.0}"));
            let players = player_total(online, overview.player_limits.get(server));
            Line::from(vec![
                Span::styled(
                    format!(" {:<7} ", server.to_uppercase()),
                    Style::default().fg(ACCENT),
                ),
                Span::raw(format!("{tps} TPS · {tick} мс · {players} игр.")),
            ])
        })
        .collect::<Vec<_>>();
    frame.render_widget(Paragraph::new(rows).block(block(" Серверы проекта ")), area);
}

fn render_project_operations(frame: &mut Frame, app: &App, area: Rect) {
    let mut lines = app
        .overview
        .iter()
        .flat_map(|view| &view.operations)
        .filter(|operation| operation.terminal == Some(false))
        .map(|operation| {
            format!(
                "{} · {} · {}",
                operation
                    .server_id
                    .as_deref()
                    .unwrap_or_default()
                    .to_uppercase(),
                operation.kind,
                operation.phase.as_deref().unwrap_or_default(),
            )
        })
        .take(usize::from(area.height.saturating_sub(2)))
        .collect::<Vec<_>>();
    if lines.is_empty() {
        lines.push("Активных операций нет.".to_owned());
    }
    frame.render_widget(
        Paragraph::new(lines.join("\n")).block(block(" Текущие операции ")),
        area,
    );
}

fn render_metrics(
    frame: &mut Frame,
    app: &App,
    area: Rect,
    title: &str,
    keys: &[(&str, &str, &str)],
) {
    let current = app
        .overview
        .as_ref()
        .filter(|v| v.selected_server.as_deref() == app.server());
    let slots = current.and_then(|view| {
        view.selected_server
            .as_ref()
            .and_then(|server| view.player_limits.get(server))
    });
    let mut lines = Vec::new();
    for (key, label, unit) in keys {
        let metric = current.and_then(|v| v.metrics.iter().find(|m| &m.key == key));
        let value = metric
            .and_then(|m| m.value)
            .map(|v| {
                if *key == "game_players" {
                    player_total(format!("{v:.0}"), slots)
                } else {
                    format!("{v:.1} {unit}")
                }
            })
            .unwrap_or_else(|| match metric.map(|m| m.state.as_str()) {
                Some("stale") => "устарело".into(),
                Some("invalid") => "неоднозначные данные".into(),
                _ => "нет данных".into(),
            });
        let value = match app.reset_progress.as_ref() {
            Some(progress) if *key == "game_players" && progress.players_disconnected() => {
                player_total("0".into(), slots)
            }
            Some(progress)
                if matches!(*key, "game_mspt" | "game_tps") && progress.server_stopped() =>
            {
                "—".into()
            }
            _ => value,
        };
        let tone = if *key == "game_tps" && value != "—" {
            metric
                .filter(|m| m.state == "fresh")
                .and_then(|m| m.value)
                .map_or(MUTED, crate::tps_grid::color)
        } else {
            ACCENT
        };
        lines.push(Line::from(vec![
            Span::styled(format!(" {label:<17}"), Style::default().fg(MUTED)),
            Span::styled(value, Style::default().fg(tone)),
        ]));
    }
    let state = current
        .map(|v| v.metrics_status.as_str())
        .unwrap_or("unavailable");
    let warning = match state {
        "disabled" => Some(" Мониторинг не подключён"),
        "unavailable" => Some(" Мониторинг недоступен"),
        "partial" => Some(" Часть показателей недоступна"),
        _ => None,
    };
    if let Some(warning) = warning {
        lines.push(Line::styled(warning, Style::default().fg(MUTED)));
    }
    frame.render_widget(Paragraph::new(lines).block(block(title)), area);
}

#[cfg(test)]
mod forge_tests {
    use super::*;

    #[test]
    fn forge_tps_separates_rcon_rows_and_colors_the_total_and_slow_dimensions() {
        let rows = forge_tps_lines(
            "dj2",
            "Dim 0 (overworld) : Mean tick time: 2.00 ms. Mean TPS: 20.000\n\
             Dim -1 (nether): Mean tick time: 63.12 ms. Mean TPS: 15.843\
             Overall: Mean tick time: 66.0 ms. Mean TPS: 15.151\nExtra status",
        )
        .unwrap();
        assert_eq!(rows[4].spans[0].content.trim(), "Весь сервер");
        assert_eq!(rows[5].spans[0].content.trim(), "0 (overworld)");
        assert_eq!(
            rows[5].spans[2].style.fg,
            Some(crate::tps_grid::color(20.0))
        );
        assert_eq!(
            rows[6].spans[2].style.fg,
            Some(crate::tps_grid::color(15.843))
        );
        assert_eq!(rows.last().unwrap().spans[0].content, "Extra status");
        assert!(forge_tps_lines("dj2", "You may not use this command").is_none());
    }
}
