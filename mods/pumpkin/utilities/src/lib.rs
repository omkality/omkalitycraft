//! Player utility commands for the pinned Pumpkin server.
mod claims;
mod moderation;
use std::{
    collections::BTreeMap,
    fs, io,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

use pumpkin_plugin_api::{
    Context, Plugin, PluginMetadata, Server,
    command::{
        Arg, ArgumentType, Command, CommandError, CommandNode, CommandSender, ConsumedArgs,
        StringType,
    },
    commands::CommandHandler,
    common::{BlockPos, Position},
    permission::{Permission, PermissionDefault},
    player::Player,
    register_plugin,
    scheduler::SchedulerExt,
    text::TextComponent,
    uuid::{self, Uuid},
    world::World,
};
use serde::{Deserialize, Serialize};

const OVERWORLD: &str = "minecraft:overworld";
const HOME_LIMIT: usize = 3;
const REQUEST_TTL: Duration = Duration::from_secs(30);
const RTP_COOLDOWN: Duration = Duration::from_secs(60);
const RTP_RADIUS: i32 = 2_500;

#[derive(Clone, Deserialize, Serialize)]
struct Location {
    world: String,
    x: f64,
    y: f64,
    z: f64,
    yaw: f32,
    pitch: f32,
}

impl Location {
    fn player(player: &Player) -> Self {
        let (x, y, z) = player.get_position();
        Self {
            world: player.get_world().get_dimension(),
            x,
            y,
            z,
            yaw: player.get_yaw(),
            pitch: player.get_pitch(),
        }
    }

    fn position(&self) -> Position {
        (self.x, self.y, self.z)
    }
}

type Homes = BTreeMap<String, BTreeMap<String, Location>>;

struct Request {
    from: Uuid,
    from_key: String,
    name: String,
    expires: Instant,
}

#[derive(Default)]
struct State {
    homes: Homes,
    back: BTreeMap<String, Location>,
    incoming: BTreeMap<String, Request>,
    rtp: BTreeMap<String, Instant>,
}

#[derive(Clone, Copy)]
enum Action {
    Guide,
    ClaimGuide,
    SetHome,
    Home,
    Homes,
    DelHome,
    Spawn,
    Back,
    Tpa,
    Accept,
    Deny,
    Rtp,
}

struct UtilityCommand {
    action: Action,
    with_name: bool,
    state: Arc<Mutex<State>>,
    claims: claims::Claims,
    path: PathBuf,
}

fn error(message: impl Into<String>) -> CommandError {
    CommandError::CommandFailed(TextComponent::text(&message.into()))
}

fn write_json(path: &Path, value: &impl Serialize) -> io::Result<()> {
    let tmp = path.with_extension("tmp");
    let bytes = serde_json::to_vec(value)?;
    let mut file = fs::File::create(&tmp)?;
    use std::io::Write;
    file.write_all(&bytes)?;
    file.sync_all()?;
    fs::rename(&tmp, path)
}

fn register_public(
    context: &Context,
    name: &str,
    description: &str,
    tree: Command,
) -> Result<(), String> {
    let permission = format!("omkality-utilities:command.{name}");
    context.register_permission(&Permission {
        node: permission.clone(),
        description: description.into(),
        default: PermissionDefault::Allow,
        children: vec![],
    })?;
    context.register_command(tree, &permission);
    Ok(())
}

fn write_metrics(server: Server, path: &Path) {
    if let Ok(now) = SystemTime::now().duration_since(UNIX_EPOCH) {
        let _ = write_json(
            path,
            &serde_json::json!({
                "time": now.as_secs_f64(),
                "mspt": server.get_mspt(),
                // The pinned ABI reports processing capacity, matching 1000 / MSPT.
                "tps": server.get_tps().min(20.0),
            }),
        );
    }
}

fn player_name(value: &str) -> bool {
    (1..=16).contains(&value.len())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

fn get_world(server: &Server, name: &str) -> Option<World> {
    server.get_world_by_name(name).or_else(|| {
        name.strip_prefix("minecraft:")
            .and_then(|path| server.get_world_by_name(path))
    })
}

fn teleport(player: &Player, world: World, target: &Location) -> Result<(), CommandError> {
    if !world.get_world_border().contains(target.x, target.z) {
        return Err(error("Точка находится за границей мира."));
    }
    player.teleport(
        target.position(),
        Some(target.yaw),
        Some(target.pitch),
        world,
    );
    Ok(())
}

fn make_landing(world: &World, x: i32, z: i32) -> Option<Location> {
    let fx = f64::from(x) + 0.5;
    let fz = f64::from(z) + 0.5;
    if !world.get_world_border().contains(fx, fz)
        || world
            .get_chunk(x.div_euclid(16), z.div_euclid(16))
            .is_none()
    {
        return None;
    }
    let top = world.get_top_block_y(x, z);
    let motion = world.get_motion_blocking_height(x, z);
    [top + 1, motion, motion + 1].into_iter().find_map(|y| {
        if !(-63..=318).contains(&y) {
            return None;
        }
        let ground = world.get_block_state(BlockPos { x, y: y - 1, z });
        let name = ground
            .block_name
            .strip_prefix("minecraft:")
            .unwrap_or(&ground.block_name);
        if (!ground.is_full_cube && !ground.up_side_solid)
            || ground.is_liquid
            || name.ends_with("_leaves")
            || matches!(
                name,
                "magma_block"
                    | "cactus"
                    | "powder_snow"
                    | "lava"
                    | "tnt"
                    | "campfire"
                    | "soul_campfire"
            )
            || !world.get_block_state(BlockPos { x, y, z }).is_air
            || !world.get_block_state(BlockPos { x, y: y + 1, z }).is_air
        {
            return None;
        }
        Some(Location {
            world: world.get_dimension(),
            x: fx,
            y: f64::from(y),
            z: fz,
            yaw: 0.0,
            pitch: 0.0,
        })
    })
}

impl UtilityCommand {
    fn run(
        &self,
        sender: &CommandSender,
        server: &Server,
        args: ConsumedArgs,
    ) -> Result<String, CommandError> {
        let player = sender
            .as_player()
            .ok_or_else(|| error("Эта команда доступна игроку в мире."))?;
        let player_id = player.get_id();
        let id = uuid::to_string(player_id);
        let name = if self.with_name {
            match args.get_value("name") {
                Arg::Simple(value) if player_name(&value) => value,
                _ => {
                    return Err(error(
                        "Укажите имя до 16 символов. Допустимы латинские буквы, цифры и подчёркивание.",
                    ));
                }
            }
        } else {
            "home".into()
        };
        match self.action {
            Action::Guide => {
                for line in [
                    "OmkalityCraft · Команды Pumpkin",
                    "/spawn — спавн, /rtp — случайная безопасная точка, /back — назад.",
                    "/sethome <имя> — сохранить дом, /home <имя> — вернуться домой.",
                    "/homes — список домов, /delhome <имя> — удалить дом.",
                    "/tpa <ник> — запросить телепорт. /tpaccept — принять, /tpdeny — отклонить.",
                ] {
                    player.send_system_message(TextComponent::text(line), false);
                }
                Ok("/rghelp — как занять чанк, проверить владельца и дать доступ другу.".into())
            }
            Action::ClaimGuide => {
                for line in [
                    "Приваты · OmkalityCraft",
                    "За пределами спавна /claim занимает чанк 16 × 16 блоков. Лимит — 50 чанков.",
                    "/claiminfo показывает владельца, /unclaim снимает ваш приват.",
                    "/trust <ник> даёт доступ другу, /untrust <ник> отзывает его.",
                ] {
                    player.send_system_message(TextComponent::text(line), false);
                }
                Ok("Подробности в лаунчере, раздел «Памятка игрока» → «Приваты».".into())
            }
            Action::SetHome | Action::DelHome => {
                let current = Location::player(&player);
                let name = name.to_ascii_lowercase();
                let mut state = self
                    .state
                    .lock()
                    .map_err(|_| error("Хранилище домов недоступно."))?;
                let mut homes = state.homes.clone();
                let entries = homes.entry(id.clone()).or_default();
                let output = if matches!(self.action, Action::SetHome) {
                    if entries.len() >= HOME_LIMIT && !entries.contains_key(&name) {
                        return Err(error(format!("Можно сохранить до {HOME_LIMIT} домов.")));
                    }
                    entries.insert(name.clone(), current);
                    format!("Дом «{name}» сохранён.")
                } else {
                    if entries.remove(&name).is_none() {
                        return Err(error(format!("Дом «{name}» не найден.")));
                    }
                    if entries.is_empty() {
                        homes.remove(&id);
                    }
                    format!("Дом «{name}» удалён.")
                };
                write_json(&self.path, &homes).map_err(|_| error("Не удалось сохранить дома."))?;
                state.homes = homes;
                Ok(output)
            }
            Action::Homes => {
                let state = self
                    .state
                    .lock()
                    .map_err(|_| error("Хранилище домов недоступно."))?;
                Ok(state.homes.get(&id).map_or_else(
                    || "У вас пока нет сохранённых домов.".into(),
                    |homes| {
                        format!(
                            "Ваши дома · {}",
                            homes.keys().cloned().collect::<Vec<_>>().join(", ")
                        )
                    },
                ))
            }
            Action::Home | Action::Back => {
                let is_home = matches!(self.action, Action::Home);
                let target = {
                    let state = self
                        .state
                        .lock()
                        .map_err(|_| error("Хранилище телепортов недоступно."))?;
                    if is_home {
                        state
                            .homes
                            .get(&id)
                            .and_then(|homes| homes.get(&name.to_ascii_lowercase()))
                            .cloned()
                    } else {
                        state.back.get(&id).cloned()
                    }
                }
                .ok_or_else(|| {
                    error(if is_home {
                        "Дом не найден."
                    } else {
                        "Нет точки возврата."
                    })
                })?;
                let world = get_world(server, &target.world)
                    .ok_or_else(|| error("Мир назначения недоступен."))?;
                self.move_player(&player, id, world, &target, is_home)?;
                Ok(if is_home {
                    "Вы дома."
                } else {
                    "Вы вернулись в предыдущую точку."
                }
                .into())
            }
            Action::Spawn => {
                let world =
                    get_world(server, OVERWORLD).ok_or_else(|| error("Спавн недоступен."))?;
                let spawn = world.get_spawn_location();
                let mut target = [0, -1, 1, -3, 3]
                    .into_iter()
                    .find_map(|dx| {
                        [0, -1, 1, -3, 3]
                            .into_iter()
                            .find_map(|dz| make_landing(&world, spawn.pos.x + dx, spawn.pos.z + dz))
                    })
                    .ok_or_else(|| error("Безопасная точка спавна пока недоступна."))?;
                target.yaw = spawn.yaw;
                target.pitch = spawn.pitch;
                self.move_player(&player, id, world, &target, true)?;
                Ok("Вы на спавне.".into())
            }
            Action::Tpa => {
                let target = server
                    .get_player_by_name(&name)
                    .ok_or_else(|| error("Игрок сейчас не в игре."))?;
                let target_key = uuid::to_string(target.get_id());
                if id == target_key {
                    return Err(error("Выберите другого игрока."));
                }
                let sender_name = player.get_name();
                let name = target.get_name();
                {
                    let mut state = self
                        .state
                        .lock()
                        .map_err(|_| error("Запросы телепортации недоступны."))?;
                    let now = Instant::now();
                    state.incoming.retain(|_, request| request.expires > now);
                    if state.incoming.contains_key(&target_key)
                        || state
                            .incoming
                            .values()
                            .any(|request| request.from_key == id)
                    {
                        return Err(error("Уже есть активный запрос телепортации."));
                    }
                    state.incoming.insert(
                        target_key,
                        Request {
                            from: player_id,
                            from_key: id,
                            name: sender_name.clone(),
                            expires: now + REQUEST_TTL,
                        },
                    );
                }
                target.send_system_message(TextComponent::text(&format!(
                    "{sender_name} хочет телепортироваться к вам. /tpaccept или /tpdeny. Запрос действует 30 секунд."
                )), false);
                Ok(format!("Запрос отправлен игроку {name}."))
            }
            Action::Accept | Action::Deny => {
                let request = self
                    .state
                    .lock()
                    .map_err(|_| error("Запросы телепортации недоступны."))?
                    .incoming
                    .remove(&id)
                    .filter(|request| request.expires > Instant::now())
                    .ok_or_else(|| error("Нет активного запроса."))?;
                let source = server
                    .get_player_by_uuid(request.from)
                    .ok_or_else(|| error("Игрок вышел из игры."))?;
                if matches!(self.action, Action::Accept) {
                    let target = Location::player(&player);
                    self.move_player(
                        &source,
                        uuid::to_string(request.from),
                        player.get_world(),
                        &target,
                        true,
                    )?;
                    source.send_system_message(
                        TextComponent::text("Запрос принят. Вы телепортировались."),
                        false,
                    );
                    Ok(format!("Вы приняли запрос от {}.", request.name))
                } else {
                    source.send_system_message(
                        TextComponent::text("Запрос телепортации отклонён."),
                        false,
                    );
                    Ok(format!("Вы отклонили запрос от {}.", request.name))
                }
            }
            Action::Rtp => {
                let world = player.get_world();
                if world.get_dimension() != OVERWORLD {
                    return Err(error("Случайная телепортация доступна в Обычном мире."));
                }
                {
                    let mut state = self
                        .state
                        .lock()
                        .map_err(|_| error("Телепортация недоступна."))?;
                    let now = Instant::now();
                    state.rtp.retain(|_, expires| *expires > now);
                    if let Some(expires) = state.rtp.get(&id) {
                        return Err(error(format!(
                            "Повторите через {} с.",
                            (*expires - now).as_secs() + 1
                        )));
                    }
                }
                let (x, _, z) = player.get_position();
                let world_id = world.get_dimension();
                let target = [RTP_RADIUS, 320, 128]
                    .into_iter()
                    .find_map(|radius| {
                        let width = (2 * radius + 1) as u64;
                        (0..12).find_map(|_| {
                            let random = uuid::generate();
                            let dx = (random.high % width) as i32 - radius;
                            let dz = (random.low % width) as i32 - radius;
                            let pos_x = x.floor() as i32 + dx;
                            let pos_z = z.floor() as i32 + dz;
                            (dx.abs().max(dz.abs()) >= 64
                                && self.claims.public_landing(&world_id, pos_x, pos_z))
                            .then(|| make_landing(&world, pos_x, pos_z))
                            .flatten()
                        })
                    })
                    .ok_or_else(|| {
                        error("В загруженных чанках нет безопасной точки. Попробуйте ещё раз.")
                    })?;
                self.move_player(&player, id.clone(), world, &target, true)?;
                self.state
                    .lock()
                    .map_err(|_| error("Телепортация недоступна."))?
                    .rtp
                    .insert(id, Instant::now() + RTP_COOLDOWN);
                Ok("Вы телепортировались в случайную точку.".into())
            }
        }
    }

    fn move_player(
        &self,
        player: &Player,
        id: String,
        world: World,
        destination: &Location,
        remember: bool,
    ) -> Result<(), CommandError> {
        let previous = Location::player(player);
        // Pumpkin can synchronously re-enter the guest during a teleport.
        // Never hold the state mutex while invoking a host action.
        teleport(player, world, destination)?;
        let mut state = self
            .state
            .lock()
            .map_err(|_| error("Хранилище телепортов недоступно."))?;
        if remember {
            state.back.insert(id, previous);
        } else {
            state.back.remove(&id);
        }
        Ok(())
    }
}

impl CommandHandler for UtilityCommand {
    fn handle(
        &self,
        sender: CommandSender,
        server: Server,
        args: ConsumedArgs,
    ) -> Result<i32, CommandError> {
        let message = self.run(&sender, &server, args)?;
        sender.send_message(TextComponent::text(&message));
        Ok(1)
    }
}

struct Utilities;

impl Plugin for Utilities {
    fn new() -> Self {
        Self
    }

    fn metadata(&self) -> PluginMetadata {
        PluginMetadata {
            name: "omkality-utilities".into(),
            version: env!("CARGO_PKG_VERSION").into(),
            authors: vec!["OmkalityCraft".into()],
            description: "Дома и телепорты в OmkalityCraft".into(),
            dependencies: vec![],
            permissions: vec!["fs.write.data".into()],
        }
    }

    fn on_load(&self, context: Context) -> Result<(), String> {
        let data = PathBuf::from(context.get_data_folder());
        moderation::register(&context, &data)?;
        let path = data.join("homes.json");
        let claims = claims::Claims::load(&context, data.join("claims.json"))?;
        claims.register_commands(&context)?;
        let metrics = data.join("metrics.json");
        context.schedule_repeating_task(20, 100, move |server| write_metrics(server, &metrics));
        let homes = match fs::read(&path) {
            Ok(raw) => serde_json::from_slice(&raw).map_err(|_| "Failed to decode saved homes")?,
            Err(err) if err.kind() == io::ErrorKind::NotFound => Homes::new(),
            Err(err) => return Err(format!("Failed to read saved homes: {}", err.kind())),
        };
        let state = Arc::new(Mutex::new(State {
            homes,
            ..State::default()
        }));
        for (command, description, action, optional, required) in [
            ("guide", "Памятка по командам сервера", Action::Guide, false, false),
            ("rghelp", "Как занять территорию и дать доступ", Action::ClaimGuide, false, false),
            ("sethome", "Сохранить дом", Action::SetHome, true, false),
            ("home", "Телепортироваться домой", Action::Home, true, false),
            (
                "homes",
                "Показать список домов",
                Action::Homes,
                false,
                false,
            ),
            ("delhome", "Удалить дом", Action::DelHome, true, false),
            ("spawn", "Вернуться на спавн", Action::Spawn, false, false),
            (
                "back",
                "Вернуться в предыдущую точку",
                Action::Back,
                false,
                false,
            ),
            (
                "tpa",
                "Попросить телепорт к игроку",
                Action::Tpa,
                false,
                true,
            ),
            (
                "tpaccept",
                "Принять запрос телепорта",
                Action::Accept,
                false,
                false,
            ),
            (
                "tpdeny",
                "Отклонить запрос телепорта",
                Action::Deny,
                false,
                false,
            ),
            (
                "rtp",
                "Телепортироваться в случайную точку",
                Action::Rtp,
                false,
                false,
            ),
        ] {
            let handler = |with_name| UtilityCommand {
                action,
                with_name,
                state: state.clone(),
                claims: claims.clone(),
                path: path.clone(),
            };
            let mut tree = Command::new(&[command.into()], description);
            if !required {
                tree = tree.execute(handler(false));
            }
            if optional || required {
                tree = tree.then(
                    CommandNode::argument("name", &ArgumentType::String(StringType::SingleWord))
                        .execute(handler(true)),
                );
            }
            register_public(&context, command, description, tree)?;
        }
        Ok(())
    }
}

register_plugin!(Utilities);
