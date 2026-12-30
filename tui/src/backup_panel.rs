use crate::protocol::BackupEntry;
use ratatui::{
    Frame,
    crossterm::event::KeyCode,
    layout::{Constraint, Layout, Rect},
    text::{Line, Span},
    widgets::{Paragraph, Wrap},
};
use unicode_segmentation::UnicodeSegmentation;

pub enum Input {
    Copy(String),
    Download(String),
    Refresh,
    Status,
    Create,
}

struct Status {
    message: String,
    scroll: u16,
}

impl Status {
    fn draw(&mut self, frame: &mut Frame, area: Rect, server: &str) {
        let [title, body] =
            Layout::vertical([Constraint::Length(1), Constraint::Min(1)]).areas(area);
        frame.render_widget(
            Line::from(format!(
                "{} · обновление статуса каждые 5 с",
                server.to_uppercase()
            )),
            title,
        );
        // Use the same visual rows for scrolling and rendering, even for long paths.
        let mut rows = Vec::new();
        for mut line in self.message.lines() {
            let mut width = 0;
            while let Some((end, _)) = line.grapheme_indices(true).find(|(index, glyph)| {
                width += Span::raw(*glyph).width();
                *index > 0 && width > usize::from(body.width)
            }) {
                let split = line[..end].rfind(' ').map_or(end, |i| i + 1);
                rows.push(Line::raw(&line[..split]));
                line = &line[split..];
                width = 0;
            }
            rows.push(Line::raw(line));
        }
        self.scroll = self
            .scroll
            .min(rows.len().saturating_sub(body.height.into()) as u16);
        frame.render_widget(Paragraph::new(rows).scroll((self.scroll, 0)), body);
    }
}

pub struct Panel {
    pub server: String,
    rows: Vec<BackupEntry>,
    selected: usize,
    confirm: Option<bool>,
    notice: String,
    reveal_path: bool,
    downloads: bool,
    status: Option<Status>,
}

impl Panel {
    pub fn new(server: String, downloads: bool) -> Self {
        Self {
            server,
            rows: Vec::new(),
            selected: 0,
            confirm: None,
            notice: String::new(),
            reveal_path: false,
            downloads,
            status: None,
        }
    }

    pub fn list(&mut self, rows: Vec<BackupEntry>) {
        self.rows = rows;
        self.selected = self.selected.min(self.rows.len().saturating_sub(1));
        self.reveal_path = false;
        self.notice.clear();
    }

    pub fn created(&mut self, row: BackupEntry) {
        self.rows.retain(|entry| entry.path != row.path);
        self.rows.insert(0, row);
        self.rows.truncate(6);
        self.selected = 0;
        self.notice("Копия на VPS готова.");
    }

    pub fn notice(&mut self, value: &str) {
        self.notice = value.to_owned();
    }

    pub fn dismiss(&mut self) -> bool {
        self.status.take().is_some() || self.confirm.take().is_some()
    }

    fn supports_status(&self) -> bool {
        matches!(self.server.as_str(), "dj2" | "cte2" | "horizon")
    }

    /// Only the status view polls the backend, never the ZIP list.
    pub fn showing_status(&self) -> bool {
        self.status.is_some()
    }

    /// Replace the visible report without resetting its current scroll position.
    pub fn update_status(&mut self, message: String) {
        if let Some(status) = &mut self.status {
            status.message = message;
        }
    }

    pub fn key(&mut self, key: KeyCode) -> Option<Input> {
        if let Some(status) = &mut self.status {
            match key {
                KeyCode::Up => status.scroll = status.scroll.saturating_sub(1),
                KeyCode::Down => status.scroll = status.scroll.saturating_add(1),
                KeyCode::PageUp => status.scroll = status.scroll.saturating_sub(10),
                KeyCode::PageDown => status.scroll = status.scroll.saturating_add(10),
                KeyCode::Char('r') => return Some(Input::Status),
                KeyCode::Char('s') => {
                    self.status = None;
                    return Some(Input::Status);
                }
                _ => {}
            }
            return None;
        }
        if let Some(approved) = &mut self.confirm {
            return match key {
                KeyCode::Left => {
                    *approved = false;
                    None
                }
                KeyCode::Right => {
                    *approved = true;
                    None
                }
                KeyCode::Enter => self
                    .confirm
                    .take()
                    .filter(|yes| *yes)
                    .map(|_| Input::Create),
                _ => None,
            };
        }
        match key {
            KeyCode::Up => self.selected = self.selected.saturating_sub(1),
            KeyCode::Down => {
                self.selected = (self.selected + 1).min(self.rows.len().saturating_sub(1))
            }
            KeyCode::Char('n') => self.confirm = Some(false),
            KeyCode::Char('s') if self.supports_status() => {
                self.status = Some(Status {
                    message: "Загружаем статус…".into(),
                    scroll: 0,
                });
                return Some(Input::Status);
            }
            KeyCode::Char('p') => self.reveal_path = !self.reveal_path,
            KeyCode::Char('r') => return Some(Input::Refresh),
            KeyCode::Enter if self.downloads => {
                return self
                    .rows
                    .get(self.selected)
                    .map(|row| Input::Download(row.path.clone()));
            }
            KeyCode::Char('c') | KeyCode::Enter => {
                return self
                    .rows
                    .get(self.selected)
                    .map(|row| Input::Copy(row.path.clone()));
            }
            _ => {}
        }
        None
    }

    pub fn draw(&mut self, frame: &mut Frame, area: Rect) {
        if let Some(status) = &mut self.status {
            return status.draw(frame, area, &self.server);
        }
        let mut title = format!("Резервные копии · {}", self.server.to_uppercase());
        if self.supports_status() && self.confirm.is_none() {
            title.push_str(" · s статус");
        }
        let mut lines = vec![Line::from(title), Line::from("")];
        for (index, row) in self.rows.iter().enumerate() {
            let mark = if index == self.selected { "›" } else { " " };
            lines.push(Line::from(format!(
                "{mark} {} · {:.1} МиБ",
                row.clock,
                row.bytes as f64 / (1024.0 * 1024.0),
            )));
        }
        if self.rows.is_empty() && self.notice.is_empty() {
            lines.push(Line::from("Готовых архивов пока нет."));
        }
        lines.push(Line::from(""));
        if let Some(approved) = self.confirm {
            lines.push(Line::from("Создать резервную копию мира?"));
            if self.server == "pumpkin" {
                lines.push(Line::from("Pumpkin остановится на время создания копии."));
            }
            lines.push(Line::from(if approved {
                "  Нет    › Да"
            } else {
                "› Нет      Да"
            }));
            lines.push(Line::from("←/→ выбор · Enter подтвердить · Esc отменить"));
        } else {
            if self.reveal_path
                && let Some(row) = self.rows.get(self.selected)
            {
                lines.push(Line::from(row.path.as_str()));
            }
            if !self.notice.is_empty() {
                lines.push(Line::from(self.notice.as_str()));
            }
            lines.push(Line::from(if self.downloads {
                "↑/↓ выбрать · Enter скачать · c копировать · p путь"
            } else {
                "↑/↓ выбрать · c копировать · p путь"
            }));
            lines.push(Line::from("n создать копию · r обновить · Esc назад"));
        }
        frame.render_widget(Paragraph::new(lines).wrap(Wrap { trim: false }), area);
    }
}
