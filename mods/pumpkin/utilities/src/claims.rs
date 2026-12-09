//! Chunk claims and spawn protection. Cancellation happens before the game mutation.
use std::{
    collections::{BTreeMap, BTreeSet},
    fs, io,
    path::PathBuf,
    sync::{Arc, Mutex},
};

use pumpkin_plugin_api::{
    Context, Server,
    command::{
        Arg, ArgumentType, Command, CommandError, CommandNode, CommandSender, ConsumedArgs,
        StringType,
    },
    commands::CommandHandler,
    common::BlockPos,
    events::{
        BlockBreakEvent, BlockBurnEvent, BlockExplodeEvent, BlockFromToEvent, BlockMultiPlaceEvent,
        BlockPistonExtendEvent, BlockPistonRetractEvent, BlockPlaceEvent, EntityChangeBlockEvent,
        EntityDamageByEntityEvent, EventData, EventHandler, EventPriority, PlayerInteractEvent,
    },
    player::Player,
    text::TextComponent,
    uuid, world,
};
use serde::{Deserialize, Serialize};

use crate::{OVERWORLD, error, get_world, player_name, register_public, write_json};

const CLAIMS_PER_PLAYER: usize = 50;
const TRUST_LIMIT: usize = 16;
const SPAWN_RADIUS: u32 = 24;
const FORBIDDEN: &str = "У вас нет доступа к этому привату.";

#[derive(Clone, Debug, Deserialize, Eq, Ord, PartialEq, PartialOrd, Serialize)]
struct Chunk(String, i32, i32);

impl Chunk {
    fn at(world: String, x: i32, z: i32) -> Self {
        Self(world, x.div_euclid(16), z.div_euclid(16))
    }

    fn label(&self) -> String {
        format!("{} · {}, {}", self.0, self.1, self.2)
    }
}

#[derive(Clone, Deserialize, Serialize)]
struct Claim {
    owner: String,
    owner_name: String,
    trusted: BTreeSet<String>,
}

#[derive(Clone)]
pub(crate) struct Claims {
    claims: Arc<Mutex<BTreeMap<Chunk, Claim>>>,
    file: PathBuf,
    spawn_x: i32,
    spawn_z: i32,
}

impl Claims {
    pub(crate) fn load(context: &Context, file: PathBuf) -> Result<Self, String> {
        let mut saved: Vec<(Chunk, Claim)> = match fs::read(&file) {
            Ok(raw) => serde_json::from_slice(&raw).map_err(|_| "Failed to decode saved claims")?,
            Err(err) if err.kind() == io::ErrorKind::NotFound => Vec::new(),
            Err(err) => return Err(format!("Failed to read saved claims: {}", err.kind())),
        };
        let world =
            get_world(&context.get_server(), OVERWORLD).ok_or("Overworld is unavailable")?;
        let legacy = world.get_id();
        for (Chunk(dimension, ..), _) in &mut saved {
            if *dimension == legacy {
                // Older saves used the shared level name for every dimension.
                *dimension = OVERWORLD.to_owned();
            }
        }
        let count = saved.len();
        let claims: BTreeMap<_, _> = saved.into_iter().collect();
        if claims.len() != count
            || claims
                .keys()
                .any(|Chunk(_, x, z)| x.unsigned_abs() > 1_875_000 || z.unsigned_abs() > 1_875_000)
        {
            return Err("Invalid saved claims".into());
        }
        let spawn = world.get_spawn_location().pos;
        let result = Self {
            claims: Arc::new(Mutex::new(claims)),
            file,
            spawn_x: spawn.x,
            spawn_z: spawn.z,
        };
        result.register_hooks(context)?;
        Ok(result)
    }

    fn register_hooks(&self, context: &Context) -> Result<(), String> {
        context.register_event_handler::<BlockBreakEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<BlockPlaceEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<BlockMultiPlaceEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<PlayerInteractEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<BlockBurnEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<BlockExplodeEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<BlockFromToEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<BlockPistonExtendEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<BlockPistonRetractEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<EntityChangeBlockEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        context.register_event_handler::<EntityDamageByEntityEvent, _>(
            self.clone(),
            EventPriority::High,
            true,
        )?;
        Ok(())
    }

    fn player_in_spawn(&self, player: &Player) -> bool {
        let (x, _, z) = player.get_position();
        self.in_spawn(
            &player.get_world().get_dimension(),
            x.floor() as i32,
            z.floor() as i32,
        )
    }

    fn in_spawn(&self, world: &str, x: i32, z: i32) -> bool {
        world == OVERWORLD
            && x.abs_diff(self.spawn_x) <= SPAWN_RADIUS
            && z.abs_diff(self.spawn_z) <= SPAWN_RADIUS
    }

    fn chunk_touches_spawn(&self, key: &Chunk) -> bool {
        let Chunk(world, x, z) = key;
        world == OVERWORLD
            && interval_distance(x * 16, x * 16 + 15, self.spawn_x) <= SPAWN_RADIUS
            && interval_distance(z * 16, z * 16 + 15, self.spawn_z) <= SPAWN_RADIUS
    }

    pub(crate) fn public_landing(&self, world: &str, x: i32, z: i32) -> bool {
        let key = Chunk::at(world.to_owned(), x, z);
        !self.in_spawn(world, x, z)
            && self
                .claims
                .lock()
                .is_ok_and(|claims| !claims.contains_key(&key))
    }

    fn permits(&self, player: &Player, world: &str, pos: &BlockPos) -> bool {
        if self.in_spawn(world, pos.x, pos.z) {
            return false;
        }
        let id = uuid::to_string(player.get_id());
        let key = Chunk::at(world.to_owned(), pos.x, pos.z);
        self.claims.lock().is_ok_and(|claims| {
            claims
                .get(&key)
                .is_none_or(|claim| claim.owner == id || claim.trusted.contains(&id))
        })
    }

    fn close_to_protected(&self, x: i32, z: i32, radius: u32) -> bool {
        // The fluid, piston and explosion events in the pinned API omit their dimension.
        (x.abs_diff(self.spawn_x) <= SPAWN_RADIUS + radius
            && z.abs_diff(self.spawn_z) <= SPAWN_RADIUS + radius)
            || self.claims.lock().is_ok_and(|claims| {
                claims.keys().any(|Chunk(_, cx, cz)| {
                    interval_distance(cx * 16, cx * 16 + 15, x) <= radius
                        && interval_distance(cz * 16, cz * 16 + 15, z) <= radius
                })
            })
    }

    fn piston_crosses_boundary(&self, pos: BlockPos, direction: &str) -> bool {
        let (dx, dz) = match direction.to_ascii_lowercase().as_str() {
            "north" => (0, -1),
            "south" => (0, 1),
            "west" => (-1, 0),
            "east" => (1, 0),
            "up" | "down" => return false,
            _ => return self.close_to_protected(pos.x, pos.z, 13),
        };
        let Ok(claims) = self.claims.lock() else {
            return true;
        };
        let worlds = claims
            .keys()
            .map(|key| key.0.as_str())
            .chain([OVERWORLD])
            .collect::<BTreeSet<_>>();
        worlds.into_iter().any(|world| {
            let from_spawn = self.in_spawn(world, pos.x, pos.z);
            let from = claims.get(&Chunk::at(world.to_owned(), pos.x, pos.z));
            (1..=13).any(|distance| {
                let x = pos.x + dx * distance;
                let z = pos.z + dz * distance;
                let to = claims.get(&Chunk::at(world.to_owned(), x, z));
                from_spawn != self.in_spawn(world, x, z)
                    || from.map(|claim| (&claim.owner, &claim.trusted))
                        != to.map(|claim| (&claim.owner, &claim.trusted))
            })
        })
    }

    pub(crate) fn register_commands(&self, context: &Context) -> Result<(), String> {
        for (name, description, kind, requires_player) in [
            ("claim", "Заприватить текущий чанк", Kind::Claim, false),
            (
                "unclaim",
                "Удалить приват текущего чанка",
                Kind::Unclaim,
                false,
            ),
            (
                "claiminfo",
                "Показать владельца текущего чанка",
                Kind::Info,
                false,
            ),
            ("claims", "Показать мои приваты", Kind::List, false),
            (
                "trust",
                "Дать игроку доступ к текущему привату",
                Kind::Trust,
                true,
            ),
            (
                "untrust",
                "Отозвать доступ к текущему привату",
                Kind::Untrust,
                true,
            ),
        ] {
            let handler = ClaimCommand {
                state: self.clone(),
                kind,
            };
            let tree = Command::new(&[name.into()], description);
            let tree = if requires_player {
                tree.then(
                    CommandNode::argument("name", &ArgumentType::String(StringType::SingleWord))
                        .execute(handler),
                )
            } else {
                tree.execute(handler)
            };
            register_public(context, name, description, tree)?;
        }
        Ok(())
    }
}

fn interval_distance(low: i32, high: i32, value: i32) -> u32 {
    value.abs_diff(value.clamp(low, high))
}

fn denied(player: &Player) {
    player.send_system_message(TextComponent::text(FORBIDDEN), false);
}

impl EventHandler<BlockPlaceEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<BlockPlaceEvent>,
    ) -> EventData<BlockPlaceEvent> {
        if !self.permits(
            &event.player,
            &event.player.get_world().get_dimension(),
            &event.block_pos,
        ) {
            event.cancelled = true;
            denied(&event.player);
        }
        event
    }
}

impl EventHandler<BlockMultiPlaceEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<BlockMultiPlaceEvent>,
    ) -> EventData<BlockMultiPlaceEvent> {
        let world = event.target_world.get_dimension();
        if event
            .placed_blocks
            .iter()
            .any(|(pos, _)| !self.permits(&event.player, &world, pos))
        {
            event.cancelled = true;
            denied(&event.player);
        }
        event
    }
}

impl EventHandler<BlockBreakEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<BlockBreakEvent>,
    ) -> EventData<BlockBreakEvent> {
        if let Some(player) = &event.player {
            if !self.permits(
                player,
                &player.get_world().get_dimension(),
                &event.block_pos,
            ) {
                event.cancelled = true;
                denied(player);
            }
        } else if self.close_to_protected(event.block_pos.x, event.block_pos.z, 0) {
            event.cancelled = true;
        }
        event
    }
}

fn chest_other_half(world: &world::World, pos: BlockPos) -> Option<BlockPos> {
    let properties = world::get_block_properties(world.get_block_state_id(pos));
    let property = |key| {
        properties
            .iter()
            .find(|(name, _)| name == key)
            .map(|(_, value)| value.as_str())
    };
    let sign = match property("type")? {
        "left" => 1,
        "right" => -1,
        _ => return None,
    };
    let (x, z) = match property("facing")? {
        "north" => (sign, 0),
        "south" => (-sign, 0),
        "east" => (0, sign),
        "west" => (0, -sign),
        _ => return None,
    };
    Some(BlockPos {
        x: pos.x + x,
        y: pos.y,
        z: pos.z + z,
    })
}

impl EventHandler<PlayerInteractEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<PlayerInteractEvent>,
    ) -> EventData<PlayerInteractEvent> {
        if let Some(pos) = event.clicked_pos {
            let world = event.player.get_world();
            let id = world.get_dimension();
            let chest = matches!(
                event
                    .block
                    .strip_prefix("minecraft:")
                    .unwrap_or(&event.block),
                "chest" | "trapped_chest"
            );
            if !self.permits(&event.player, &id, &pos)
                || (chest
                    && chest_other_half(&world, pos)
                        .is_some_and(|other| !self.permits(&event.player, &id, &other)))
            {
                event.cancelled = true;
                denied(&event.player);
            }
        }
        event
    }
}

impl EventHandler<BlockBurnEvent> for Claims {
    fn handle(&self, _: Server, mut event: EventData<BlockBurnEvent>) -> EventData<BlockBurnEvent> {
        let pos = event.block_pos;
        event.cancelled |= !self.public_landing(&event.target_world.get_dimension(), pos.x, pos.z);
        event
    }
}

impl EventHandler<BlockExplodeEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<BlockExplodeEvent>,
    ) -> EventData<BlockExplodeEvent> {
        let power = f64::from(event.yield_rate).recip();
        // Cover the native explosion rays and preserve natural explosions farther away.
        let radius = (4.0 * power).ceil().clamp(2.0, 256.0) as u32;
        event.cancelled |= self.close_to_protected(event.block_pos.x, event.block_pos.z, radius);
        event
    }
}

impl EventHandler<BlockFromToEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<BlockFromToEvent>,
    ) -> EventData<BlockFromToEvent> {
        let from = event.from_pos;
        let to = event.to_pos;
        // Allow fluid behavior within an area. Protect its boundary from external flow.
        event.cancelled |= self.close_to_protected(to.x, to.z, 0)
            && (from.x.div_euclid(16) != to.x.div_euclid(16)
                || from.z.div_euclid(16) != to.z.div_euclid(16)
                || !self.close_to_protected(from.x, from.z, 0));
        event
    }
}

impl EventHandler<BlockPistonExtendEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<BlockPistonExtendEvent>,
    ) -> EventData<BlockPistonExtendEvent> {
        // A piston may move up to twelve blocks. The API does not expose the moved list.
        let pos = event.block_pos;
        event.cancelled |= self.piston_crosses_boundary(pos, &event.direction);
        event
    }
}

impl EventHandler<BlockPistonRetractEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<BlockPistonRetractEvent>,
    ) -> EventData<BlockPistonRetractEvent> {
        let pos = event.block_pos;
        event.cancelled |= self.piston_crosses_boundary(pos, &event.direction);
        event
    }
}

impl EventHandler<EntityChangeBlockEvent> for Claims {
    fn handle(
        &self,
        _: Server,
        mut event: EventData<EntityChangeBlockEvent>,
    ) -> EventData<EntityChangeBlockEvent> {
        event.cancelled |= self.close_to_protected(event.block_pos.x, event.block_pos.z, 0);
        event
    }
}

impl EventHandler<EntityDamageByEntityEvent> for Claims {
    fn handle(
        &self,
        server: Server,
        mut event: EventData<EntityDamageByEntityEvent>,
    ) -> EventData<EntityDamageByEntityEvent> {
        let players = server.get_all_players();
        let attacker = players
            .iter()
            .find(|player| player.as_entity().get_id() == event.damager_id as u32);
        let defender = players
            .iter()
            .find(|player| player.as_entity().get_id() == event.entity_id as u32);
        if let (Some(attacker), Some(defender)) = (attacker, defender) {
            event.cancelled |= self.player_in_spawn(attacker) || self.player_in_spawn(defender);
        }
        event
    }
}

#[derive(Clone, Copy)]
enum Kind {
    Claim,
    Unclaim,
    Info,
    List,
    Trust,
    Untrust,
}

struct ClaimCommand {
    state: Claims,
    kind: Kind,
}

impl CommandHandler for ClaimCommand {
    fn handle(
        &self,
        sender: CommandSender,
        server: Server,
        args: ConsumedArgs,
    ) -> Result<i32, CommandError> {
        let player = sender
            .as_player()
            .ok_or_else(|| error("Команда доступна игроку в мире."))?;
        let (x, _, z) = player.get_position();
        let key = Chunk::at(
            player.get_world().get_dimension(),
            x.floor() as i32,
            z.floor() as i32,
        );
        let id = uuid::to_string(player.get_id());
        let owner_name = player.get_name();
        let target = if matches!(self.kind, Kind::Trust | Kind::Untrust) {
            let Arg::Simple(name) = args.get_value("name") else {
                return Err(error("Укажите ник игрока."));
            };
            if !player_name(&name) {
                return Err(error("Укажите ник игрока."));
            }
            let target = server
                .get_player_by_name(&name)
                .ok_or_else(|| error("Игрок должен быть в игре."))?;
            Some((uuid::to_string(target.get_id()), target.get_name()))
        } else {
            None
        };
        let message = {
            let mut claims = self
                .state
                .claims
                .lock()
                .map_err(|_| error("Хранилище приватов недоступно."))?;
            match self.kind {
                Kind::Info => claims.get(&key).map_or_else(
                    || {
                        if self.state.chunk_touches_spawn(&key) {
                            "Охраняемая зона спавна.".into()
                        } else {
                            "Этот чанк свободен.".into()
                        }
                    },
                    |claim| format!("Приват · {} · {}", claim.owner_name, key.label()),
                ),
                Kind::List => {
                    let owned = claims
                        .iter()
                        .filter(|(_, row)| row.owner == id)
                        .map(|(key, _)| key.label())
                        .collect::<Vec<_>>();
                    if owned.is_empty() {
                        "У вас пока нет приватов.".into()
                    } else {
                        format!("Ваши приваты\n{}", owned.join("\n"))
                    }
                }
                _ => {
                    let mut modified = claims.clone();
                    let message = match self.kind {
                        Kind::Claim => {
                            if self.state.chunk_touches_spawn(&key) {
                                return Err(error("В зоне спавна нельзя ставить приват."));
                            }
                            if modified.contains_key(&key) {
                                return Err(error("Этот чанк уже занят."));
                            }
                            if modified.values().filter(|claim| claim.owner == id).count()
                                >= CLAIMS_PER_PLAYER
                            {
                                return Err(error(format!(
                                    "Можно занять до {CLAIMS_PER_PLAYER} чанков."
                                )));
                            }
                            modified.insert(
                                key.clone(),
                                Claim {
                                    owner: id,
                                    owner_name,
                                    trusted: BTreeSet::new(),
                                },
                            );
                            format!("Чанк заприватили · {}", key.label())
                        }
                        kind => {
                            let claim = modified
                                .get_mut(&key)
                                .filter(|claim| claim.owner == id)
                                .ok_or_else(|| error("Этот чанк вам не принадлежит."))?;
                            if matches!(kind, Kind::Unclaim) {
                                modified.remove(&key);
                                format!("Приват снят · {}", key.label())
                            } else {
                                let (target, name) =
                                    target.ok_or_else(|| error("Укажите ник игрока."))?;
                                if target == id {
                                    return Err(error("Выберите другого игрока."));
                                }
                                if matches!(kind, Kind::Trust) {
                                    if claim.trusted.len() >= TRUST_LIMIT
                                        && !claim.trusted.contains(&target)
                                    {
                                        return Err(error("Достигнут лимит участников привата."));
                                    }
                                    claim.trusted.insert(target);
                                    format!("Игроку {name} открыт доступ к привату.")
                                } else {
                                    claim.trusted.remove(&target);
                                    format!("Доступ игрока {name} отозван.")
                                }
                            }
                        }
                    };
                    let entries: Vec<_> = modified.iter().collect();
                    write_json(&self.state.file, &entries)
                        .map_err(|_| error("Не удалось сохранить изменение привата."))?;
                    *claims = modified;
                    message
                }
            }
        };
        sender.send_message(TextComponent::text(&message));
        Ok(1)
    }
}
