//! OmkalityCraft utilities for the pinned Horizon server SDK.

mod protection;
mod travel;

use std::{
    collections::BTreeMap,
    sync::{Mutex, OnceLock},
};

use mod_api::{
    AttachmentCodec, AttachmentError, AttachmentType, Command, CommandArgumentValue, CommandSource,
    Compound, Flow, Holder, Hooks, PlayerDiedEvent, PlayerLoggedInEvent, PlayerLoggedOutEvent,
    PlayerRef, RegisterCommandsEvent, Registrar, RegistrationContext, RunModCommandEvent,
    ServerHost, ServerTickEvent, StatType, Tag, Text, TicketController, serde_json,
};

const MOD_ID: &str = "omk_utilities";
const REQUEST_TICKS: u64 = 20 * 60;
const NEWCOMER_PLAY_TICKS: i32 = 3 * 60 * 60 * 20;
const MAX_HOMES: usize = 5;
const COMMANDS: &[&str] = &[
    "guide",
    "rghelp",
    "sethome [name:word]",
    "home [name:word]",
    "delhome [name:word]",
    "homes",
    "back",
    "tpa <target:player>",
    "tpaccept",
    "tpdeny",
    "spawn",
    "rtp",
    "claim",
    "unclaim",
    "claiminfo",
    "trust <target:player>",
    "untrust <target:player>",
];

type Position = (String, [f64; 3], [f32; 2]);
type Homes = BTreeMap<String, Position>;

const HOMES: AttachmentType<Homes> = AttachmentType {
    namespace: MOD_ID,
    name: "homes",
    default: BTreeMap::new,
    codec: Some(AttachmentCodec {
        encode: |data| {
            let json = serde_json::to_string(data).map_err(|_| AttachmentError::Encode)?;
            Ok([("homes".into(), Tag::String(json.as_str().into()))].into())
        },
        decode: |data: &Compound| {
            let Some(Tag::String(json)) = data.get(&"homes".into()) else {
                return Err(AttachmentError::Decode);
            };
            let homes: Homes = serde_json::from_str(&json.to_string_lossy())
                .map_err(|_| AttachmentError::Decode)?;
            if homes.len() > MAX_HOMES
                || homes
                    .iter()
                    .any(|(name, position)| !valid_name(name) || !valid_position(position))
            {
                return Err(AttachmentError::Decode);
            }
            Ok(homes)
        },
    }),
    copy_on_death: true,
    sync: false,
};

#[derive(Default)]
struct State {
    tick: u64,
    requests: BTreeMap<u128, (u128, u64)>,
    previous: BTreeMap<u128, Position>,
    rtp: BTreeMap<u128, u64>,
    searches: BTreeMap<u128, travel::Search>,
    spawn_notice: BTreeMap<u128, u64>,
}

#[derive(Default)]
struct Mod {
    state: Mutex<State>,
    travel: OnceLock<TicketController>,
}

fn valid_name(name: &str) -> bool {
    (1..=16).contains(&name.len())
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'))
}

fn valid_position((dimension, position, rotation): &Position) -> bool {
    !dimension.is_empty()
        && dimension.len() <= 128
        && position
            .iter()
            .all(|coordinate| coordinate.abs() < 30_000_000.0)
        && rotation.iter().all(|angle| angle.is_finite())
}

fn current_position(host: &dyn ServerHost, player: PlayerRef) -> Option<Position> {
    let point = (
        player.dimension(host)?.to_string(),
        player.entity().position(host)?,
        player.entity().rotation(host)?,
    );
    valid_position(&point).then_some(point)
}

fn tell(host: &mut dyn ServerHost, player: PlayerRef, message: impl Into<String>) {
    let _ = player.tell(host, Text::literal(message.into()));
}

fn show_guide(host: &mut dyn ServerHost, player: PlayerRef, claims_only: bool) {
    let lines: &[&str] = if claims_only {
        &[
            "Приваты · OmkalityCraft",
            "За пределами спавна /claim занимает чанк 16 × 16 блоков. Лимит — 50 чанков.",
            "/claiminfo покажет владельца. /unclaim снимет ваш приват.",
            "/trust <ник> даёт доступ другу в игре, /untrust <ник> отзывает его.",
            "Подробнее в лаунчере → Памятка игрока → Приваты.",
        ]
    } else {
        &[
            "OmkalityCraft · Команды Horizon",
            "/spawn — спавн, /rtp — случайная безопасная точка, /back — назад.",
            "/sethome <имя> — сохранить дом, /home <имя> — вернуться домой.",
            "/homes — список домов, /delhome <имя> — удалить дом.",
            "/tpa <ник> — запросить телепорт. /tpaccept — принять, /tpdeny — отклонить.",
            "/rghelp — как занять чанк, проверить владельца и дать доступ другу.",
        ]
    };
    for line in lines {
        tell(host, player, *line);
    }
}

impl Mod {
    fn move_player(&self, host: &mut dyn ServerHost, player: PlayerRef, point: &Position) -> bool {
        let old = current_position(host, player);
        let (dimension, pos, rotation) = point;
        if !valid_position(point)
            || !player
                .entity()
                .teleport_to_level(host, dimension, *pos, Some(*rotation))
        {
            return false;
        }
        if let Some(old) = old {
            self.state
                .lock()
                .unwrap()
                .previous
                .insert(player.uuid(), old);
        }
        true
    }

    fn home_command(
        &self,
        host: &mut dyn ServerHost,
        player: PlayerRef,
        root: &str,
        command: &mod_api::CommandInvocation,
    ) -> String {
        let holder = Holder::Player(player.uuid());
        let Ok(current) = HOMES.get_existing(host, holder) else {
            return "Не удалось прочитать дома.".into();
        };
        let mut homes = current.unwrap_or_default();
        if root == "homes" {
            return if homes.is_empty() {
                "У вас пока нет домов. Используйте /sethome.".into()
            } else {
                format!(
                    "Ваши дома: {}",
                    homes.keys().cloned().collect::<Vec<_>>().join(", ")
                )
            };
        }
        let name = match command.argument("name") {
            Some(CommandArgumentValue::String(value)) if valid_name(value) => value.to_ascii_lowercase(),
            None => "home".into(),
            _ => return "В имени дома можно использовать до 16 латинских букв, цифр, дефисов и подчёркиваний.".into(),
        };
        match root {
            "home" => {
                let Some(point) = homes.get(&name) else {
                    return format!("Дом «{name}» не найден.");
                };
                if self.move_player(host, player, point) {
                    format!("Вы дома · {name}.")
                } else {
                    "Переместиться в дом сейчас не удалось.".into()
                }
            }
            "sethome" => {
                if homes.len() >= MAX_HOMES && !homes.contains_key(&name) {
                    return format!("Можно сохранить до {MAX_HOMES} домов.");
                }
                let Some(point) = current_position(host, player) else {
                    return "Текущая позиция недоступна.".into();
                };
                homes.insert(name.clone(), point);
                match HOMES.set(host, holder, homes) {
                    Ok(()) => format!("Дом «{name}» сохранён."),
                    Err(_) => "Не удалось сохранить дом.".into(),
                }
            }
            "delhome" => {
                if homes.remove(&name).is_none() {
                    return format!("Дом «{name}» не найден.");
                }
                match HOMES.set(host, holder, homes) {
                    Ok(()) => format!("Дом «{name}» удалён."),
                    Err(_) => "Не удалось удалить дом.".into(),
                }
            }
            _ => unreachable!(),
        }
    }

    fn request(
        &self,
        host: &mut dyn ServerHost,
        player: PlayerRef,
        value: Option<&CommandArgumentValue>,
    ) -> String {
        let Some(CommandArgumentValue::Player(target)) = value else {
            return "Укажите игрока, который сейчас в игре.".into();
        };
        if player.uuid() == target.uuid() {
            return "Вы уже находитесь рядом с собой.".into();
        }
        {
            let mut state = self.state.lock().unwrap();
            let tick = state.tick;
            state.requests.retain(|_, (_, expiry)| *expiry > tick);
            if state.requests.contains_key(&target.uuid())
                || state
                    .requests
                    .values()
                    .any(|(requester, _)| *requester == player.uuid())
            {
                return "Есть активный запрос. Дождитесь ответа или окончания минуты.".into();
            }
            state
                .requests
                .insert(target.uuid(), (player.uuid(), tick + REQUEST_TICKS));
        }
        let sender = player.name(host).unwrap_or_default();
        tell(
            host,
            *target,
            format!("{sender} хочет к вам. /tpaccept принять, /tpdeny отклонить."),
        );
        "Запрос отправлен на одну минуту.".into()
    }

    fn random_travel(&self, host: &mut dyn ServerHost, player: PlayerRef) -> String {
        if player
            .dimension(host)
            .is_none_or(|dimension| dimension.to_string() != protection::OVERWORLD)
        {
            return "Случайный телепорт доступен в Верхнем мире.".into();
        }
        let tick = {
            let mut state = self.state.lock().unwrap();
            let tick = state.tick;
            state.rtp.retain(|_, expiry| *expiry > tick);
            if state.rtp.contains_key(&player.uuid()) {
                return "Подождите минуту между случайными телепортами.".into();
            }
            if state.searches.contains_key(&player.uuid()) {
                return "Уже ищем безопасное место.".into();
            }
            tick
        };
        if let Some(point) = travel::random(host, tick, player.uuid())
            && self.move_player(host, player, &point)
        {
            self.state
                .lock()
                .unwrap()
                .rtp
                .insert(player.uuid(), tick + REQUEST_TICKS);
            "Вы перемещены в безопасную точку.".into()
        } else if self.state.lock().unwrap().searches.len() >= 2 {
            "Сейчас выполняется другой случайный телепорт. Повторите чуть позже.".into()
        } else if let Some(controller) = self.travel.get()
            && let Some(search) = travel::Search::start(host, *controller, player.uuid(), tick)
        {
            self.state
                .lock()
                .unwrap()
                .searches
                .insert(player.uuid(), search);
            "Ищем безопасное место…".into()
        } else {
            "Не удалось найти безопасное место. Попробуйте позже.".into()
        }
    }

    fn advance_travel(&self, host: &mut dyn ServerHost, tick: u64) {
        let Some(&controller) = self.travel.get() else {
            return;
        };
        let searches = std::mem::take(&mut self.state.lock().unwrap().searches);
        for (uuid, search) in searches {
            let player = host.player(uuid).filter(|player| {
                player
                    .dimension(host)
                    .is_some_and(|id| id.to_string() == protection::OVERWORLD)
            });
            let Some(player) = player else {
                search.release(host, controller, uuid);
                continue;
            };
            if let Some(point) = search.landing(host)
                && self.move_player(host, player, &point)
            {
                self.state
                    .lock()
                    .unwrap()
                    .rtp
                    .insert(uuid, tick + REQUEST_TICKS);
                search.release(host, controller, uuid);
                tell(host, player, "Вы перемещены в безопасную точку.");
            } else if search.expires <= tick {
                search.release(host, controller, uuid);
                tell(
                    host,
                    player,
                    "Не удалось найти безопасное место. Попробуйте позже.",
                );
            } else {
                self.state.lock().unwrap().searches.insert(uuid, search);
            }
        }
    }

    fn respond(&self, host: &mut dyn ServerHost, player: PlayerRef, accept: bool) -> String {
        let sender = {
            let mut state = self.state.lock().unwrap();
            let tick = state.tick;
            state
                .requests
                .remove(&player.uuid())
                .filter(|(_, expiry)| *expiry > tick)
        };
        let Some((sender, _)) = sender else {
            return "Активного запроса нет.".into();
        };
        let Some(requester) = host.player(sender) else {
            return "Отправитель уже вышел из игры.".into();
        };
        if !accept {
            tell(host, requester, "Запрос на телепорт отклонён.");
            return "Запрос отклонён.".into();
        }
        if let Some(point) = current_position(host, player)
            && self.move_player(host, requester, &point)
        {
            tell(host, requester, "Запрос принят. Вы перемещены.");
            "Запрос принят.".into()
        } else {
            tell(host, requester, "Телепорт сейчас недоступен.");
            "Телепорт сейчас недоступен.".into()
        }
    }
}

#[mod_api::horizon_mod]
impl Hooks for Mod {
    fn register(&self, registrar: &mut dyn Registrar, _: &RegistrationContext) {
        let _ = self
            .travel
            .set(registrar.register_ticket_controller("rtp", false));
    }

    fn register_commands(&self, _: &mut dyn ServerHost, event: &mut RegisterCommandsEvent<'_>) {
        event
            .commands
            .extend(COMMANDS.iter().map(|usage| Command::new(*usage)));
    }

    fn player_logged_in(&self, host: &mut dyn ServerHost, event: &mut PlayerLoggedInEvent<'_>) {
        if let Some(player) = host.player(event.player)
            && host
                .players()
                .player_stat(player, StatType::Custom, "minecraft:play_time")
                .is_some_and(|ticks| (0..NEWCOMER_PLAY_TICKS).contains(&ticks))
        {
            show_guide(host, player, false);
        }
    }

    fn run_mod_command(
        &self,
        host: &mut dyn ServerHost,
        event: &mut RunModCommandEvent<'_>,
    ) -> Flow {
        let Some(root) = event.command.literals.first().map(String::as_str) else {
            return Flow::Continue;
        };
        let CommandSource::Player { player, .. } = *event.source else {
            return Flow::Continue;
        };
        let message = match root {
            "guide" | "rghelp" => {
                show_guide(host, player, root == "rghelp");
                return Flow::Cancel;
            }
            "home" | "homes" | "sethome" | "delhome" => {
                self.home_command(host, player, root, event.command)
            }
            "tpa" => self.request(host, player, event.command.argument("target")),
            "tpaccept" | "tpdeny" => self.respond(host, player, root == "tpaccept"),
            "claim" | "unclaim" | "trust" | "untrust" | "claiminfo" => {
                protection::command(host, player, root, event.command.argument("target"))
            }
            "spawn" => match travel::spawn(host) {
                Some(point) if self.move_player(host, player, &point) => "Вы на спавне.".into(),
                _ => "Безопасная точка спавна пока недоступна.".into(),
            },
            "rtp" => self.random_travel(host, player),
            "back" => {
                let point = self
                    .state
                    .lock()
                    .unwrap()
                    .previous
                    .get(&player.uuid())
                    .cloned();
                match point {
                    Some(point) if self.move_player(host, player, &point) => "Вы вернулись.".into(),
                    _ => "Место для возвращения недоступно.".into(),
                }
            }
            _ => return Flow::Continue,
        };
        tell(host, player, message);
        Flow::Cancel
    }

    fn break_block(
        &self,
        host: &mut dyn ServerHost,
        event: &mut mod_api::BreakBlockEvent<'_>,
    ) -> Flow {
        let Some(player) = host.players().acting_player() else {
            return Flow::Continue;
        };
        if let Some((dimension, _, _)) = current_position(host, player)
            && !protection::permits(host, &dimension, event.pos, Some(player.uuid()))
        {
            if protection::in_spawn(host, &dimension, event.pos) {
                let mut state = self.state.lock().unwrap();
                let now = state.tick;
                let next = state.spawn_notice.entry(player.uuid()).or_default();
                if now >= *next {
                    *next = now + 40;
                    drop(state);
                    tell(
                        host,
                        player,
                        "Территория спавна защищена. Введите /rtp, чтобы найти место для игры.",
                    );
                }
            }
            return Flow::Cancel;
        }
        Flow::Continue
    }

    fn right_click_block(
        &self,
        host: mod_api::HostSide<'_>,
        event: &mut mod_api::RightClickBlockEvent<'_>,
    ) -> Flow {
        let mod_api::HostSide::Server(host) = host else {
            return Flow::Continue;
        };
        let Some((dimension, _, _)) = protection::actor_position(host, event.click.player) else {
            return Flow::Continue;
        };
        let point = event.click.pos;
        let face = event.click.hit.face;
        let adjacent = [point[0] + face[0], point[1] + face[1], point[2] + face[2]];
        if !protection::permits(host, &dimension, point, Some(event.click.player))
            || (event.click.stack.is_some()
                && !protection::permits(host, &dimension, adjacent, Some(event.click.player)))
        {
            *event.cancellation_result = mod_api::InteractionResult::Fail;
            return Flow::Cancel;
        }
        Flow::Continue
    }

    fn attack_entity(
        &self,
        host: &mut dyn ServerHost,
        event: &mut mod_api::AttackEntityEvent<'_>,
    ) -> Flow {
        if event.kind == "minecraft:player"
            && (protection::in_spawn(host, event.dimension, protection::block(event.pos))
                || host
                    .players()
                    .acting_player()
                    .and_then(|player| current_position(host, player))
                    .is_some_and(|(dimension, pos, _)| {
                        protection::in_spawn(host, &dimension, protection::block(pos))
                    }))
        {
            return Flow::Cancel;
        }
        Flow::Continue
    }

    fn hears_projectile_impacts(
        &self,
        _: &dyn mod_api::Host,
        event: &mut mod_api::HearsProjectileImpactsEvent,
    ) {
        event.hears = true;
    }

    fn projectile_impact(
        &self,
        host: &mut dyn ServerHost,
        event: &mut mod_api::ProjectileImpactEvent<'_>,
    ) -> Flow {
        if event.entity_kind == "minecraft:player"
            && let Some((owner, dimension, pos)) = protection::entity_position(host, event.owner)
            && owner
                .kind(host)
                .is_some_and(|kind| kind.id(host) == "minecraft:player")
            && (protection::in_spawn(host, &dimension, pos)
                || protection::in_spawn(host, event.dimension, protection::block(event.at)))
        {
            return Flow::Cancel;
        }
        Flow::Continue
    }

    fn entity_mob_griefing(
        &self,
        host: &dyn mod_api::Host,
        event: &mut mod_api::EntityMobGriefingEvent,
    ) {
        if let Some(level) = event.entity.level(host)
            && let Some(dimension) = level.dimension().id(host)
            && let Some(point) = event.entity.position(host)
            && protection::in_spawn(host, &dimension, protection::block(point))
        {
            event.can_grief = false;
        }
    }

    fn living_destroy_block(
        &self,
        host: &mut dyn ServerHost,
        event: &mut mod_api::LivingDestroyBlockEvent<'_>,
    ) -> Flow {
        if let Some((_, dimension, _)) = protection::entity_position(host, event.entity)
            && !protection::permits(host, &dimension, event.pos, None)
        {
            return Flow::Cancel;
        }
        Flow::Continue
    }

    fn explosion_detonate(
        &self,
        host: &mut dyn ServerHost,
        event: &mut mod_api::ExplosionDetonateEvent<'_>,
    ) {
        event
            .blocks
            .retain(|point| protection::permits(host, event.dimension, *point, None));
    }

    fn server_tick(&self, host: &mut dyn ServerHost, event: &mut ServerTickEvent<'_>) {
        let tick = event.context.tick.get();
        self.state.lock().unwrap().tick = tick;
        if tick % 5 == 0 {
            self.advance_travel(host, tick);
        }
    }

    fn player_died(&self, host: &mut dyn ServerHost, event: &mut PlayerDiedEvent<'_>) {
        if let Some(point) = host
            .player(event.player)
            .and_then(|player| current_position(host, player))
        {
            self.state
                .lock()
                .unwrap()
                .previous
                .insert(event.player, point);
        }
    }

    fn player_logged_out(&self, _: &mut dyn ServerHost, event: &mut PlayerLoggedOutEvent<'_>) {
        let mut state = self.state.lock().unwrap();
        state.previous.remove(&event.player);
        state.spawn_notice.remove(&event.player);
        state
            .requests
            .retain(|target, (requester, _)| *target != event.player && *requester != event.player);
    }
}
