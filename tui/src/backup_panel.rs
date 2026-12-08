use crate::protocol::BackupEntry;
use ratatui::{
    Frame,
    crossterm::event::KeyCode,
    layout::Rect,
    text::Line,
    widgets::{Paragraph, Wrap},
};

pub enum Input {
    Copy(String),
    Download(String),
    Refresh,
    Create,
}

pub struct Panel {
    pub server: String,
    rows: Vec<BackupEntry>,
    selected: usize,
    confirm: Option<bool>,
    notice: String,
    reveal_path: bool,
    downloads: bool,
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
        self.confirm.take().is_some()
    }

    pub fn key(&mut self, key: KeyCode) -> Option<Input> {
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

    pub fn draw(&self, frame: &mut Frame, area: Rect) {
        let mut lines = vec![
            Line::from(format!("Резервные копии · {}", self.server.to_uppercase())),
            Line::from(""),
        ];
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
