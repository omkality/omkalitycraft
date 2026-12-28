use crate::protocol::ConsoleResult;
use ratatui::{
    Frame,
    crossterm::event::KeyCode,
    layout::{Constraint, Layout, Rect},
    style::{Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, Clear, Paragraph, Wrap},
};
use std::collections::VecDeque;
use unicode_segmentation::UnicodeSegmentation;

const HISTORY_LIMIT: usize = 100;
pub const MAX_LINE_BYTES: usize = 1024;
const UNKNOWN: &str = "Ответ не получен. Команда могла выполниться.";

struct Recall {
    draft: String,
    cursor: usize,
    index: usize,
}

/// One open Forge command prompt. Closing it returns only the submitted history.
pub struct Panel {
    pub(super) history: VecDeque<String>,
    recall: Option<Recall>,
    pub server: String,
    line: String,
    cursor: usize,
    output: String,
    scroll: u16,
    confirm: bool,
    running: bool,
}

impl Panel {
    /// Restore this server's commands, starting with an empty prompt.
    pub fn new(server: String, history: VecDeque<String>) -> Self {
        Self {
            history,
            recall: None,
            server,
            line: String::new(),
            cursor: 0,
            output: "Введите игровую команду, например give, tp или time.".into(),
            scroll: 0,
            confirm: false,
            running: false,
        }
    }

    /// Keep the panel open during a request or when cancelling confirmation.
    pub fn dismiss(&mut self) -> bool {
        if self.confirm {
            self.confirm = false;
            self.scroll = 0;
            return true;
        }
        self.running
    }

    fn recall(&mut self, older: bool) {
        let current = self.recall.as_ref().map_or(self.history.len(), |r| r.index);
        if !older && current + 1 >= self.history.len() {
            if let Some(recall) = self.recall.take() {
                self.line = recall.draft;
                self.cursor = recall.cursor;
            }
            return;
        }
        let index = if older {
            let Some(index) = current.checked_sub(1) else {
                return;
            };
            index
        } else {
            current + 1
        };
        let recall = self.recall.get_or_insert_with(|| Recall {
            draft: std::mem::take(&mut self.line),
            cursor: self.cursor,
            index,
        });
        recall.index = index;
        self.line.clone_from(&self.history[index]);
        self.cursor = self.line.len();
    }

    // Inserting or removing a character can join its neighbours into a grapheme.
    fn align_cursor(&mut self) {
        self.cursor = self
            .line
            .grapheme_indices(true)
            .find_map(|(i, _)| (i >= self.cursor).then_some(i))
            .unwrap_or(self.line.len());
    }

    /// Edit the active draft without forwarding terminal shortcuts as command text.
    pub fn control(&mut self, key: KeyCode) {
        if self.running || self.confirm {
            return;
        }
        match key {
            KeyCode::Left => {
                self.cursor = self.line[..self.cursor]
                    .grapheme_indices(true)
                    .rev()
                    .skip_while(|(_, g)| g.trim().is_empty())
                    .take_while(|(_, g)| !g.trim().is_empty())
                    .last()
                    .map_or(0, |(i, _)| i);
            }
            KeyCode::Right => {
                self.cursor += self.line[self.cursor..]
                    .grapheme_indices(true)
                    .skip_while(|(_, g)| !g.trim().is_empty())
                    .find(|(_, g)| !g.trim().is_empty())
                    .map_or(self.line.len() - self.cursor, |(i, _)| i);
            }
            KeyCode::Char('a') => self.cursor = 0,
            KeyCode::Char('e') => self.cursor = self.line.len(),
            KeyCode::Char('u') => {
                self.line.drain(..self.cursor);
                self.cursor = 0;
            }
            KeyCode::Char('k') => self.line.truncate(self.cursor),
            _ => {}
        }
    }

    /// Only a second Enter can return a command for dispatch.
    pub fn key(&mut self, key: KeyCode) -> Option<String> {
        if self.running {
            return None;
        }
        if key == KeyCode::PageUp {
            self.scroll = self.scroll.saturating_sub(5);
            return None;
        }
        if key == KeyCode::PageDown {
            self.scroll = self.scroll.saturating_add(5);
            return None;
        }
        if self.confirm {
            if key == KeyCode::Enter {
                self.confirm = false;
                self.running = true;
                self.cursor = 0;
                self.scroll = 0;
                self.recall = None;
                let command = std::mem::take(&mut self.line);
                if self.history.back() != Some(&command) {
                    if self.history.len() == HISTORY_LIMIT {
                        self.history.pop_front();
                    }
                    self.history.push_back(command.clone());
                }
                return Some(command);
            }
            return None;
        }
        match key {
            KeyCode::Up => self.recall(true),
            KeyCode::Down => self.recall(false),
            KeyCode::Enter if !self.line.trim().is_empty() => {
                self.confirm = true;
                self.scroll = 0;
            }
            KeyCode::Char(ch)
                if !ch.is_control() && self.line.len() + ch.len_utf8() <= MAX_LINE_BYTES =>
            {
                self.line.insert(self.cursor, ch);
                self.cursor += ch.len_utf8();
                self.align_cursor();
            }
            KeyCode::Left | KeyCode::Backspace => {
                if let Some((previous, _)) =
                    self.line[..self.cursor].grapheme_indices(true).next_back()
                {
                    let end = self.cursor;
                    self.cursor = previous;
                    if key == KeyCode::Backspace {
                        self.line.drain(previous..end);
                        self.align_cursor();
                    }
                }
            }
            KeyCode::Right | KeyCode::Delete => {
                if let Some(next) = self.line[self.cursor..].graphemes(true).next() {
                    let end = self.cursor + next.len();
                    if key == KeyCode::Delete {
                        self.line.drain(self.cursor..end);
                        self.align_cursor();
                    } else {
                        self.cursor = end;
                    }
                }
            }
            KeyCode::Home => self.cursor = 0,
            KeyCode::End => self.cursor = self.line.len(),
            _ => {}
        }
        None
    }

    /// Display a correlated game reply and allow the next command.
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

    /// Never retry automatically when the server may have acted.
    pub fn lost_reply(&mut self) {
        self.set_output(UNKNOWN.into());
    }

    fn set_output(&mut self, output: String) {
        self.output = output;
        self.running = false;
        self.scroll = 0;
    }

    // Wrap by display cells, preserving spaces and long tokens such as NBT.
    fn prompt(&mut self, area: Rect) -> Paragraph<'_> {
        if self.running {
            return Paragraph::new("Выполняем команду…");
        }
        let mut rows = Vec::new();
        let mut line = Line::from("> ");
        let mut width = line.width();
        let mut caret_row = 0;
        let end_cell =
            (!self.confirm && self.cursor == self.line.len()).then_some((self.cursor, " "));
        for (i, glyph) in self.line.grapheme_indices(true).chain(end_cell) {
            let mut cell = Span::raw(glyph);
            let columns = cell.width();
            if width + columns > usize::from(area.width) && width != 0 {
                rows.push(line);
                line = Line::default();
                width = 0;
            }
            if i == self.cursor && !self.confirm {
                cell = cell.style(Style::default().add_modifier(Modifier::REVERSED));
                caret_row = rows.len();
            }
            line.push_span(cell);
            width += columns;
        }
        rows.push(line);
        let height = usize::from(area.height);
        let top = if self.confirm {
            self.scroll = self.scroll.min(rows.len().saturating_sub(height) as u16);
            usize::from(self.scroll)
        } else {
            (caret_row + 1).saturating_sub(height)
        };
        Paragraph::new(rows).scroll((top as u16, 0))
    }

    /// Show the reply and editor, or use the whole text area to review a command.
    pub fn draw(&mut self, frame: &mut Frame) {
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
        frame.render_widget(Clear, popup);
        frame.render_widget(block, popup);
        if self.confirm {
            let review = body.union(input);
            frame.render_widget(self.prompt(review), review);
            let prompt = if hint.width < 50 {
                "Enter выполнить\nEsc править · PgUp/PgDn"
            } else {
                "Enter выполнить · Esc править · PgUp/PgDn листать"
            };
            frame.render_widget(Paragraph::new(prompt).wrap(Wrap { trim: true }), hint);
            return;
        }
        let controls = if self.running {
            "Ждём ответ сервера"
        } else if hint.width < 62 {
            "↑↓ история · ←→ курсор\nEnter далее · Esc выход"
        } else {
            "↑↓ история · ←→ курсор · Ctrl+←→ по словам · Home/End\nEnter к подтверждению · PgUp/PgDn листать ответ · Esc закрыть"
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
        self.scroll = self.scroll.min(maximum_scroll as u16);
        frame.render_widget(output.scroll((self.scroll, 0)), body);
        frame.render_widget(self.prompt(input), input);
        frame.render_widget(Paragraph::new(controls).wrap(Wrap { trim: true }), hint);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ratatui::{Terminal, backend::TestBackend};

    fn type_text(panel: &mut Panel, text: &str) {
        for ch in text.chars() {
            assert_eq!(panel.key(KeyCode::Char(ch)), None);
        }
    }

    fn send(panel: &mut Panel, text: &str) {
        type_text(panel, text);
        assert_eq!(panel.key(KeyCode::Enter), None);
        assert_eq!(panel.key(KeyCode::Enter).as_deref(), Some(text));
        panel.set_output("ok".into());
    }

    #[test]
    fn recall_restores_the_original_draft_and_cursor() {
        let mut panel = Panel::new("dj2".into(), VecDeque::new());
        panel.key(KeyCode::Up);
        send(&mut panel, "say один");
        send(&mut panel, "say два");
        type_text(&mut panel, "say три");
        panel.key(KeyCode::Left);
        panel.key(KeyCode::Up);
        assert_eq!(panel.line, "say два");
        panel.key(KeyCode::Backspace);
        panel.key(KeyCode::Up);
        panel.key(KeyCode::Up);
        assert_eq!(panel.line, "say один");
        panel.key(KeyCode::Down);
        assert_eq!(panel.line, "say два");
        panel.key(KeyCode::Down);
        panel.key(KeyCode::Down);
        assert_eq!(panel.line, "say три");
        assert_eq!(panel.cursor, "say тр".len());
    }

    #[test]
    fn recall_and_edits_still_require_explicit_confirmation_after_lost_reply() {
        let mut panel = Panel::new("dj2".into(), VecDeque::new());
        type_text(&mut panel, "give Alex minecraft:stone 1");
        panel.key(KeyCode::Enter);
        assert!(panel.dismiss());
        assert!(panel.history.is_empty());
        panel.key(KeyCode::Enter);
        assert!(panel.key(KeyCode::Enter).is_some());
        assert!(panel.key(KeyCode::Up).is_none());
        assert!(panel.line.is_empty());
        panel.lost_reply();
        assert_eq!(panel.key(KeyCode::Up), None);
        assert_eq!(panel.key(KeyCode::Enter), None);
        panel.key(KeyCode::Down);
        panel.control(KeyCode::Char('u'));
        assert!(panel.dismiss());
        panel.key(KeyCode::Backspace);
        panel.key(KeyCode::Char('2'));
        assert_eq!(panel.key(KeyCode::Enter), None);
        assert_eq!(
            panel.key(KeyCode::Enter).as_deref(),
            Some("give Alex minecraft:stone 2")
        );
        assert_eq!(panel.key(KeyCode::Enter), None);
        assert_eq!(panel.history.len(), 2);
    }

    #[test]
    fn console_history_is_per_server_and_does_not_store_unsubmitted_drafts() {
        let mut app = crate::ui::App::new(false);
        let mut overview =
            crate::protocol::Overview::parse(include_bytes!("../fixtures/demo.json")).unwrap();
        overview.server_ids = vec!["dj2".into(), "cte2".into()];
        app.overview = Some(overview);
        app.open_game_console();
        let panel = app.game_console.as_mut().unwrap();
        send(panel, "say dj2");
        type_text(panel, "unfinished");
        assert!(app.dismiss_dialog());
        app.selected_server = 1;
        app.open_game_console();
        let panel = app.game_console.as_mut().unwrap();
        panel.key(KeyCode::Up);
        assert!(panel.line.is_empty());
        send(panel, "say cte2");
        assert!(app.dismiss_dialog());
        for (index, expected) in [(0, "say dj2"), (1, "say cte2")] {
            app.selected_server = index;
            app.open_game_console();
            let panel = app.game_console.as_mut().unwrap();
            assert!(panel.line.is_empty());
            panel.key(KeyCode::Up);
            assert_eq!(panel.line, expected);
            assert!(app.dismiss_dialog());
        }
    }

    #[test]
    fn history_is_bounded_and_collapses_consecutive_duplicates() {
        let mut panel = Panel::new("dj2".into(), VecDeque::new());
        for i in 0..=HISTORY_LIMIT {
            send(&mut panel, &format!("say {i}"));
            send(&mut panel, &format!("say {i}"));
        }
        assert_eq!(panel.history.len(), HISTORY_LIMIT);
        assert_eq!(panel.history[0], "say 1");
    }

    #[test]
    fn graphemes_and_word_shortcuts_never_split_text() {
        let mut panel = Panel::new("cte2".into(), VecDeque::new());
        type_text(&mut panel, "say  ле\u{301}д 👨‍💻");
        panel.key(KeyCode::Backspace);
        assert_eq!(panel.line, "say  ле\u{301}д ");
        panel.control(KeyCode::Left);
        assert_eq!(panel.cursor, 5);
        panel.key(KeyCode::Right);
        panel.key(KeyCode::Delete);
        assert_eq!(panel.line, "say  лд ");
        panel.control(KeyCode::Char('a'));
        panel.control(KeyCode::Right);
        assert_eq!(panel.cursor, 5);
        panel.control(KeyCode::Char('u'));
        assert_eq!(panel.line, "лд ");
        panel.key(KeyCode::Right);
        panel.control(KeyCode::Char('k'));
        assert_eq!(panel.line, "л");
    }

    #[test]
    fn long_commands_follow_the_cursor_and_can_be_reviewed_on_a_narrow_screen() {
        let mut panel = Panel::new("dj2".into(), VecDeque::new());
        type_text(&mut panel, &format!("say {}Конец", "界".repeat(120)));
        let mut terminal = Terminal::new(TestBackend::new(32, 13)).unwrap();
        let mut screen = |panel: &mut Panel| {
            terminal.draw(|frame| panel.draw(frame)).unwrap();
            let cells = terminal.backend().buffer().content();
            let text: String = cells.iter().map(|c| c.symbol()).collect();
            let caret = cells
                .iter()
                .find(|c| c.modifier.contains(Modifier::REVERSED));
            (text, caret.map(|c| c.symbol().to_owned()))
        };
        let (text, caret) = screen(&mut panel);
        assert!(text.contains("Конец"));
        assert_eq!(caret.as_deref(), Some(" "));
        panel.key(KeyCode::Home);
        assert_eq!(screen(&mut panel).1.as_deref(), Some("s"));
        panel.key(KeyCode::Enter);
        assert!(screen(&mut panel).0.contains("> say"));
        for _ in 0..4 {
            panel.key(KeyCode::PageDown);
            screen(&mut panel);
        }
        assert!(screen(&mut panel).0.contains("Конец"));
        assert!(panel.dismiss());
        assert_eq!(screen(&mut panel).1.as_deref(), Some("s"));
    }

    #[test]
    fn submission_requires_two_presses_and_blocks_duplicate_sends() {
        let mut panel = Panel::new("cte2".into(), VecDeque::new());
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
        let mut panel = Panel::new("dj2".into(), VecDeque::new());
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
        let mut panel = Panel::new("dj2".into(), VecDeque::new());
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
