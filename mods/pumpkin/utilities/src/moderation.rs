//! Apply the UUID restrictions already issued by the project's owner backend.

use std::{
    collections::BTreeMap,
    fs::File,
    io::{self, Read},
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::{SystemTime, UNIX_EPOCH},
};

use pumpkin_plugin_api::{
    Context, Server,
    events::{
        EventData, EventHandler, EventPriority,
        player::{player_chat::PlayerChatEvent, player_login::PlayerLoginEvent},
    },
    player::{JavaKickOptions, SocketTeardownPolicy},
    scheduler::SchedulerExt,
    text::TextComponent,
    uuid,
};
use serde::{Deserialize, Serialize};

#[derive(Clone, Deserialize, Eq, PartialEq, Serialize)]
struct Revision {
    store: String,
    revision: String,
}

#[derive(Deserialize)]
struct Ban {
    expires: u64,
    reason: String,
}

#[derive(Deserialize)]
struct Rules {
    #[serde(flatten)]
    revision: Revision,
    bans: BTreeMap<String, Ban>,
    mutes: BTreeMap<String, u64>,
}

#[derive(Clone)]
struct Moderation {
    rules: Arc<Mutex<Option<Rules>>>,
    input: PathBuf,
    receipt: PathBuf,
}

fn timestamp() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

fn read(path: &Path) -> io::Result<Rules> {
    const LIMIT: u64 = 512 * 1024;
    let mut buffer = Vec::new();
    File::open(path)?.take(LIMIT + 1).read_to_end(&mut buffer)?;
    if buffer.len() as u64 > LIMIT {
        return Err(io::Error::other("Moderation rules exceed limit"));
    }
    Ok(serde_json::from_slice(&buffer)?)
}

fn blocked(rules: &Rules, id: &str) -> Option<String> {
    rules
        .bans
        .get(id)
        .filter(|ban| ban.expires > timestamp())
        .map(|ban| format!("Вам ограничен вход. Причина: {}", ban.reason))
}

impl Moderation {
    fn refresh(&self, server: &Server) {
        let Ok(next) = read(&self.input) else {
            return;
        };
        let mut current = self.rules.lock().unwrap_or_else(|error| error.into_inner());
        if current
            .as_ref()
            .is_some_and(|rules| rules.revision == next.revision)
            && self.receipt.is_file()
        {
            return;
        }
        let revision = next.revision.clone();
        *current = Some(next);
        drop(current);
        for player in server.get_all_players() {
            let id = uuid::to_string(player.get_id());
            if let Some(reason) = self.ban(&id)
                && let Some(connection) = player.as_java()
            {
                connection.kick(JavaKickOptions {
                    reason: TextComponent::text(&reason),
                    log_to_console: true,
                    teardown_policy: SocketTeardownPolicy::Graceful,
                });
            }
        }
        let _ = super::write_json(&self.receipt, &revision);
    }

    fn ban(&self, id: &str) -> Option<String> {
        self.rules
            .lock()
            .unwrap_or_else(|error| error.into_inner())
            .as_ref()
            .and_then(|rules| blocked(rules, id))
    }
}

impl EventHandler<PlayerLoginEvent> for Moderation {
    fn handle(
        &self,
        _server: Server,
        mut event: EventData<PlayerLoginEvent>,
    ) -> EventData<PlayerLoginEvent> {
        if let Some(reason) = self.ban(&uuid::to_string(event.player.get_id())) {
            event.cancelled = true;
            event.kick_message = TextComponent::text(&reason);
        }
        event
    }
}

impl EventHandler<PlayerChatEvent> for Moderation {
    fn handle(
        &self,
        _server: Server,
        mut event: EventData<PlayerChatEvent>,
    ) -> EventData<PlayerChatEvent> {
        let id = uuid::to_string(event.player.get_id());
        let muted = self
            .rules
            .lock()
            .unwrap_or_else(|error| error.into_inner())
            .as_ref()
            .and_then(|rules| rules.mutes.get(&id))
            .is_some_and(|expires| *expires > timestamp());
        if muted {
            event.cancelled = true;
            event.player.send_system_message(
                TextComponent::text("Чат временно недоступен для вас."),
                false,
            );
        }
        event
    }
}

pub(super) fn register(context: &Context, data: &Path) -> Result<(), String> {
    let input = data.join("project-moderation.json");
    let initial = match read(&input) {
        Ok(rules) => Some(rules),
        Err(error) if error.kind() == io::ErrorKind::NotFound => None,
        Err(error) => return Err(format!("Cannot load project moderation: {}", error.kind())),
    };
    let moderation = Moderation {
        rules: Arc::new(Mutex::new(initial)),
        input,
        receipt: data.join("project-moderation.applied.json"),
    };
    context.register_event_handler::<PlayerLoginEvent, _>(
        moderation.clone(),
        EventPriority::High,
        true,
    )?;
    context.register_event_handler::<PlayerChatEvent, _>(
        moderation.clone(),
        EventPriority::High,
        true,
    )?;
    context.schedule_repeating_task(20, 20, move |server| moderation.refresh(&server));
    Ok(())
}
