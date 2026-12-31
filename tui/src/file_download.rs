//! Download receipts from the desktop SSH companion.

use std::{
    path::Path,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

const FEEDBACK_TIMEOUT: Duration = Duration::from_secs(45);

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Phase {
    Waiting,
    Choosing,
    Opening,
    Copying { received: u64, total: u64 },
    Done,
    Cancelled,
    Busy,
    Failed,
    Corrupt,
    Timeout,
    Unconfirmed,
}

impl Phase {
    fn parse(status: &str) -> Option<Self> {
        if let Some(size) = status.strip_prefix("copying ") {
            let (received, total) = size.split_once(' ')?;
            let (received, total) = (received.parse().ok()?, total.parse().ok()?);
            return (total > 0 && received <= total).then_some(Self::Copying { received, total });
        }
        Some(match status {
            "choosing" => Self::Choosing,
            "opening" => Self::Opening,
            "done" => Self::Done,
            "cancelled" => Self::Cancelled,
            "busy" => Self::Busy,
            "error" => Self::Failed,
            "corrupt" => Self::Corrupt,
            "timeout" => Self::Timeout,
            _ => return None,
        })
    }

    fn terminal(self) -> bool {
        matches!(
            self,
            Self::Done
                | Self::Cancelled
                | Self::Busy
                | Self::Failed
                | Self::Corrupt
                | Self::Timeout
                | Self::Unconfirmed
        )
    }

    fn text(self, spinner: char) -> String {
        match self {
            Self::Waiting => format!("{spinner} Открываем выбор папки…"),
            Self::Choosing => format!("{spinner} Выберите папку на компьютере"),
            Self::Opening => format!("{spinner} Подключаемся к файлу…"),
            Self::Copying { received, total } if received == total => {
                format!("{spinner} Сохраняем файл…")
            }
            Self::Copying { received, total } => {
                let percent = u128::from(received) * 100 / u128::from(total);
                let filled = (percent / 10) as usize;
                let (unit, scale) = if total < 1024 * 1024 {
                    ("КиБ", 1024.0)
                } else {
                    ("МиБ", 1024.0 * 1024.0)
                };
                format!(
                    "{}{}  {percent}%  ·  {:.1} из {:.1} {unit}",
                    "█".repeat(filled),
                    "░".repeat(10 - filled),
                    received as f64 / scale,
                    total as f64 / scale,
                )
            }
            Self::Done => "Файл сохранён в выбранную папку".into(),
            Self::Cancelled => "Скачивание отменено".into(),
            Self::Busy => "Уже идёт скачивание".into(),
            Self::Failed => "Не удалось скачать или сохранить файл".into(),
            Self::Corrupt => "Целостность архива не подтверждена".into(),
            Self::Timeout => "Сервер слишком долго не передавал данные".into(),
            Self::Unconfirmed => "Нет подтверждения скачивания".into(),
        }
    }
}

fn feedback(line: &str, ticket: &str) -> Option<(u64, Phase)> {
    let (actual, update) = line.trim_end().split_once(' ')?;
    if actual != ticket {
        return None;
    }
    let (sequence, status) = update.split_once(' ')?;
    Some((sequence.parse().ok()?, Phase::parse(status)?))
}

pub struct Download {
    label: &'static str,
    phase: Phase,
    finished: Option<Instant>,
    updates: mpsc::Receiver<Phase>,
    stop: Arc<AtomicBool>,
}

impl Download {
    pub fn start(
        current: &mut Option<Self>,
        socket: &Path,
        label: &'static str,
        selection: &[&str],
    ) {
        if current.as_ref().is_some_and(|job| !job.phase.terminal()) {
            return;
        }
        let (sender, updates) = mpsc::channel();
        let stop = Arc::new(AtomicBool::new(false));
        let worker_stop = Arc::clone(&stop);
        let socket = socket.to_owned();
        let selection = selection.iter().map(|value| (*value).to_owned()).collect();
        let _ = thread::Builder::new().spawn(move || {
            watch(&socket, selection, &worker_stop, &sender);
        });
        *current = Some(Self {
            label,
            phase: Phase::Waiting,
            finished: None,
            updates,
            stop,
        });
    }

    pub(super) fn in_progress(&self) -> bool {
        !self.phase.terminal()
    }

    pub fn poll(&mut self) {
        if self.phase.terminal() {
            return;
        }
        loop {
            let phase = match self.updates.try_recv() {
                Ok(phase) => phase,
                Err(mpsc::TryRecvError::Empty) => break,
                Err(mpsc::TryRecvError::Disconnected) => Phase::Unconfirmed,
            };
            self.phase = phase;
            if phase.terminal() {
                self.finished = Some(Instant::now());
                break;
            }
        }
    }

    pub fn line(&self, spinner: char) -> Option<(String, bool)> {
        if self
            .finished
            .is_some_and(|time| time.elapsed() >= Duration::from_secs(15))
        {
            return None;
        }
        Some((
            format!("{} · {}", self.label, self.phase.text(spinner)),
            matches!(
                self.phase,
                Phase::Failed | Phase::Corrupt | Phase::Timeout | Phase::Busy | Phase::Unconfirmed
            ),
        ))
    }
}

impl Drop for Download {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

fn watch(socket: &Path, selection: Vec<String>, stop: &AtomicBool, sender: &mpsc::Sender<Phase>) {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let ticket = format!("{now:024x}{:08x}", std::process::id());
    if !crate::backend::queue_file_download(socket, &ticket, &selection).unwrap_or(false) {
        let _ = sender.send(Phase::Failed);
        return;
    }
    let mut previous = Phase::Waiting;
    let mut sequence = 0;
    let mut last_feedback = Instant::now();
    while !stop.load(Ordering::Relaxed) {
        if let Some((next_sequence, phase)) = crate::backend::file_download_status(socket, stop)
            .and_then(|line| feedback(&line, &ticket))
            && next_sequence > sequence
        {
            sequence = next_sequence;
            last_feedback = Instant::now();
            if phase != previous {
                if sender.send(phase).is_err() || phase.terminal() {
                    return;
                }
                previous = phase;
            }
        } else if last_feedback.elapsed() >= FEEDBACK_TIMEOUT {
            let _ = sender.send(Phase::Unconfirmed);
            return;
        }
        thread::sleep(Duration::from_millis(330));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn report_only_advances_its_download_and_rejects_bad_sizes() {
        assert_eq!(feedback("old 1 done", "current"), None);
        assert_eq!(feedback("current 1 copying 1 0", "current"), None);
        assert_eq!(feedback("current 1 copying 6 5", "current"), None);
        assert_eq!(
            feedback("current 2 copying 512 1024", "current"),
            Some((
                2,
                Phase::Copying {
                    received: 512,
                    total: 1024,
                }
            ))
        );
        assert_eq!(
            feedback("current 3 cancelled", "current"),
            Some((3, Phase::Cancelled))
        );
    }

    #[test]
    fn footer_reports_percent_and_waits_for_confirmed_save() {
        let phase = Phase::Copying {
            received: 512,
            total: 1024,
        };
        assert!(phase.text('◌').contains("50%"));
        let phase = Phase::Copying {
            received: 1024,
            total: 1024,
        };
        assert!(!phase.terminal());
        assert!(phase.text('◌').contains("Сохраняем файл"));
        assert!(Phase::Done.terminal());
        assert!(Phase::Done.text('◌').contains("Файл сохранён"));
    }
}
