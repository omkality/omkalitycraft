use ratatui::{
    Frame,
    layout::Rect,
    style::{Color, Style},
};

include!("bedrock_pixels.rs");

fn gray(value: u8) -> Color {
    Color::Rgb(value, value, value)
}

pub fn draw(frame: &mut Frame, area: Rect) {
    for y in 0..area.height.min(8) {
        for x in 0..area.width.min(16) {
            let row = usize::from(y) * 2;
            let col = usize::from(x);
            frame.buffer_mut()[(area.x + x, area.y + y)]
                .set_symbol("▀")
                .set_style(
                    Style::default()
                        .fg(gray(BEDROCK[row][col]))
                        .bg(gray(BEDROCK[row + 1][col])),
                );
        }
    }
}
