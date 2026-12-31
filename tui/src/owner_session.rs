//! Lifetime of a Linux owner terminal sharing the desktop tmux socket.

use std::{
    path::Path,
    process::Command,
    sync::atomic::AtomicBool,
    time::{Duration, Instant},
};

const GRACE: Duration = Duration::from_secs(60);

#[derive(Debug, PartialEq, Eq)]
pub(super) enum State {
    Active,
    Paused,
    Finished,
}

pub(super) struct Session<'a> {
    socket: &'a Path,
    ancestors: Vec<u32>,
    next_check: Instant,
    detached: Option<Instant>,
}

impl<'a> Session<'a> {
    pub(super) fn new(socket: &'a Path) -> Self {
        // sudo may strip TMUX_PANE and allocate a different PTY. The process
        // started by tmux is still our ancestor, even with a sudo monitor.
        let mut ancestors = Vec::new();
        let mut pid = std::process::id();
        while pid > 1 && ancestors.len() < 8 {
            ancestors.push(pid);
            let Ok(status) = std::fs::read_to_string(format!("/proc/{pid}/status")) else {
                break;
            };
            let Some(parent) = status
                .lines()
                .find_map(|line| line.strip_prefix("PPid:")?.trim().parse().ok())
            else {
                break;
            };
            pid = parent;
        }
        Self {
            socket,
            ancestors,
            next_check: Instant::now(),
            detached: None,
        }
    }

    pub(super) fn poll(&mut self, busy: bool) -> State {
        if Instant::now() < self.next_check {
            return if self.detached.is_some() {
                State::Paused
            } else {
                State::Active
            };
        }
        let mut cmd = Command::new("/usr/bin/tmux");
        cmd.args(["-N", "-S"]).arg(self.socket).args([
            "list-panes",
            "-a",
            "-F",
            "#{pane_pid} #{session_attached}",
        ]);
        let attached = crate::backend::capture_limit(
            cmd,
            &AtomicBool::new(false),
            Duration::from_secs(1),
            16384,
            None,
        )
        .ok()
        .filter(|(_, ok)| *ok)
        .and_then(|(bytes, _)| attachment(std::str::from_utf8(&bytes).ok()?, &self.ancestors));
        self.observe(Instant::now(), attached, busy)
    }

    fn observe(&mut self, now: Instant, attached: Option<bool>, busy: bool) -> State {
        // Only a fresh, successful observation of our own pane permits exit.
        if attached != Some(false) {
            self.detached = None;
            self.next_check = now + Duration::from_secs(3);
            return State::Active;
        }
        self.next_check = now + Duration::from_secs(1);
        let since = *self.detached.get_or_insert(now);
        if !busy && now.duration_since(since) >= GRACE {
            State::Finished
        } else {
            State::Paused
        }
    }
}

fn attachment(rows: &str, ancestors: &[u32]) -> Option<bool> {
    let mut matched = None;
    for row in rows.lines() {
        let (pid, count) = row.split_once(' ')?;
        let pid = pid.parse::<u32>().ok()?;
        let count = count.parse::<u32>().ok()?;
        if ancestors.contains(&pid) {
            // A linked window can be visible through more than one session.
            matched = Some(matched.unwrap_or(false) || count > 0);
        }
    }
    matched
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_our_pane_and_all_its_links_count() {
        let pids = &[123, 122, 121];
        assert_eq!(attachment("10 1\n121 0\n", pids), Some(false));
        assert_eq!(attachment("121 2\n121 0\n", pids), Some(true));
        assert_eq!(attachment("123 1\n", pids), Some(true));
        for rows in ["", "12 0\n", "121 ?\n", "121 0\nmalformed"] {
            assert_eq!(attachment(rows, pids), None);
        }
    }

    #[test]
    fn reconnect_or_unknown_resets_grace_and_busy_work_defers_exit() {
        for reset in [Some(true), None] {
            let mut session = Session::new(Path::new("/unused"));
            let t = Instant::now();
            let gone = Some(false);
            assert_eq!(session.observe(t, gone, false), State::Paused);
            assert_eq!(
                session.observe(t + GRACE - Duration::from_secs(1), gone, false),
                State::Paused
            );
            assert_eq!(session.observe(t + GRACE, reset, false), State::Active);
            let again = t + GRACE * 2;
            assert_eq!(session.observe(again, gone, false), State::Paused);
            assert_eq!(session.observe(again + GRACE, gone, true), State::Paused);
            assert_eq!(
                session.observe(again + GRACE * 2, gone, false),
                State::Finished
            );
        }
    }
}
