use crate::protocol::ConsoleResult;
use ratatui::{
    Frame,
    crossterm::event::KeyCode,
    layout::{Constraint, Layout, Rect},
    style::{Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, Clear, Paragraph, Wrap},
};

pub const MAX_LINE_BYTES: usize = 1024;
const UNKNOWN: &str = "Ответ не получен. Команда могла выполниться.";

pub struct Panel {
    pub server: String,
    line: String,
    cursor: usize,
    output: String,
    scroll: u16,
    confirm: bool,
    running: bool,
}

impl Panel {
    pub fn new(server: String) -> Self {
        Self {
            server,
            line: String::new(),
            cursor: 0,
            output: "Введите игровую команду, например give, tp или time.".into(),
            scroll: 0,
            confirm: false,
            running: false,
        }
    }

    pub fn dismiss(&mut self) -> bool {
        self.running || std::mem::take(&mut self.confirm)
    }

    pub fn key(&mut self, key: KeyCode) -> Option<String> {
        if self.running {
            return None;
        }
        if self.confirm {
            if key == KeyCode::Enter {
                self.confirm = false;
                self.running = true;
                self.cursor = 0;
                self.scroll = 0;
                return Some(std::mem::take(&mut self.line));
            }
            return None;
        }
        match key {
            KeyCode::Enter if !self.line.trim().is_empty() => self.confirm = true,
            KeyCode::Char(ch)
                if !ch.is_control() && self.line.len() + ch.len_utf8() <= MAX_LINE_BYTES =>
            {
                self.line.insert(self.cursor, ch);
                self.cursor += ch.len_utf8();
            }
            KeyCode::Left | KeyCode::Backspace => {
                if let Some((previous, _)) = self.line[..self.cursor].char_indices().next_back() {
                    if key == KeyCode::Backspace {
                        self.line.drain(previous..self.cursor);
                    }
                    self.cursor = previous;
                }
            }
            KeyCode::Right | KeyCode::Delete => {
                if let Some(next) = self.line[self.cursor..].chars().next() {
                    if key == KeyCode::Delete {
                        self.line.remove(self.cursor);
                    } else {
                        self.cursor += next.len_utf8();
                    }
                }
            }
            KeyCode::Home => self.cursor = 0,
            KeyCode::End => self.cursor = self.line.len(),
            KeyCode::PageUp => self.scroll = self.scroll.saturating_sub(5),
            KeyCode::PageDown => self.scroll = self.scroll.saturating_add(5),
            _ => {}
        }
        None
    }

    pub fn finish(&mut self, receipt: ConsoleResult) {
        let output = if receipt.ok {
            if receipt.output.is_empty() {
                "Сервер ответил без текста.".into()
            } else {
                receipt.output
            }
        } else {
            match receipt.error.as_deref() {
                Some("invalid_game_command") => {
                    "Команда недоступна в этой строке. Для сохранения и остановки используйте меню сервера."
                }
                Some("unsupported_game_console") => "Игровая консоль этого сервера недоступна.",
                _ if receipt.effect == "unknown" => UNKNOWN,
                _ => "Не удалось подключиться к игровой консоли.",
            }
            .into()
        };
        self.set_output(output);
    }

    pub fn lost_reply(&mut self) {
        self.set_output(UNKNOWN.into());
    }

    fn set_output(&mut self, output: String) {
        self.output = output;
        self.running = false;
        self.scroll = 0;
    }

    pub fn draw(&self, frame: &mut Frame) {
        let area = frame.area();
        let width = area.width.saturating_sub(2).min(88);
        let height = area.height.saturating_sub(2).min(18);
        let popup = Rect::new(
            area.x + (area.width - width) / 2,
            area.y + (area.height - height) / 2,
            width,
            height,
        );
        let block = Block::default().borders(Borders::ALL).title(format!(
            " Командная строка · {} ",
            self.server.to_uppercase()
        ));
        let [body, input, hint] = Layout::vertical([
            Constraint::Min(1),
            Constraint::Length(3),
            Constraint::Length(2),
        ])
        .areas(block.inner(popup));
        let prompt = if self.running {
            Line::raw("Выполняем команду…")
        } else {
            let (before, after) = self.line.split_at(self.cursor);
            let (at_cursor, after) = after.split_at(after.chars().next().map_or(0, char::len_utf8));
            let visible_cell = if at_cursor.is_empty() { " " } else { at_cursor };
            Line::from(vec![
                Span::raw("> "),
                Span::raw(before),
                Span::styled(
                    visible_cell,
                    Style::default().add_modifier(Modifier::REVERSED),
                ),
                Span::raw(after),
            ])
        };
        let controls = if self.confirm {
            "Enter выполнить · Esc редактировать"
        } else if self.running {
            "Ждём ответ сервера"
        } else {
            "Enter к подтверждению · PgUp/PgDn листать ответ · Esc закрыть"
        };
        let output = Paragraph::new(self.output.as_str()).wrap(Wrap { trim: false });
        let width = usize::from(body.width.max(1));
        let output_rows: usize = self
            .output
            .lines()
            .map(|line| {
                ratatui::text::Line::raw(line)
                    .width()
                    .max(1)
                    .div_ceil(width)
            })
            .sum();
        let maximum_scroll = output_rows.saturating_sub(body.height.into());
        frame.render_widget(Clear, popup);
        frame.render_widget(block, popup);
        frame.render_widget(
            output.scroll((self.scroll.min(maximum_scroll as u16), 0)),
            body,
        );
        frame.render_widget(Paragraph::new(prompt).wrap(Wrap { trim: false }), input);
        frame.render_widget(Paragraph::new(controls).wrap(Wrap { trim: true }), hint);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ratatui::{Terminal, backend::TestBackend};

    #[test]
    fn submission_requires_two_presses_and_blocks_duplicate_sends() {
        let mut panel = Panel::new("cte2".into());
        for ch in "/tp Alex 0 70 0".chars() {
            panel.key(KeyCode::Char(ch));
        }
        assert_eq!(panel.key(KeyCode::Enter), None);
        assert!(panel.dismiss());
        assert_eq!(panel.key(KeyCode::Enter), None);
        assert_eq!(
            panel.key(KeyCode::Enter).as_deref(),
            Some("/tp Alex 0 70 0")
        );
        assert_eq!(panel.key(KeyCode::Enter), None);
        assert!(panel.dismiss());
        panel.lost_reply();
        assert!(!panel.dismiss());
        assert_eq!(panel.key(KeyCode::Enter), None);
    }

    #[test]
    fn editor_keeps_unicode_character_boundaries() {
        let mut panel = Panel::new("dj2".into());
        for ch in "say ща".chars() {
            panel.key(KeyCode::Char(ch));
        }
        panel.key(KeyCode::Left);
        panel.key(KeyCode::Backspace);
        panel.key(KeyCode::Char('д'));
        assert_eq!(panel.line, "say да");
    }

    #[test]
    fn editor_highlights_the_cursor_cell_without_a_placeholder_glyph() {
        let mut panel = Panel::new("dj2".into());
        let mut terminal = Terminal::new(TestBackend::new(92, 24)).unwrap();
        terminal.draw(|frame| panel.draw(frame)).unwrap();
        let cells = terminal.backend().buffer().content();
        let prompt = cells.iter().position(|cell| cell.symbol() == ">").unwrap();
        assert_eq!(cells[prompt + 2].symbol(), " ");
        assert!(cells[prompt + 2].modifier.contains(Modifier::REVERSED));

        for ch in "say да".chars() {
            panel.key(KeyCode::Char(ch));
        }
        panel.key(KeyCode::Left);
        terminal.draw(|frame| panel.draw(frame)).unwrap();
        let cells = terminal.backend().buffer().content();
        let text: String = cells[prompt..prompt + 8]
            .iter()
            .map(|cell| cell.symbol())
            .collect();
        assert_eq!(text, "> say да");
        assert!(cells[prompt + 7].modifier.contains(Modifier::REVERSED));
    }
}
