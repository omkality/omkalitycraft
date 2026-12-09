//! Spawn and chunk protection using typed server hooks and saved chunk attachments.

use mod_api::{
    AttachmentCodec, AttachmentError, AttachmentType, CommandArgumentValue, Compound, EntityRef,
    Holder, Host, PlayerRef, ServerHost, Tag, serde_json,
};

use super::{MOD_ID, Position, current_position};

pub const OVERWORLD: &str = "minecraft:overworld";
const SPAWN_RADIUS: i32 = 96;
const MAX_TRUSTED: usize = 16;

type Claim = (String, String, Vec<String>);

const CLAIM: AttachmentType<Claim> = AttachmentType {
    namespace: MOD_ID,
    name: "claim",
    default: Claim::default,
    codec: Some(AttachmentCodec {
        encode: |data| {
            let raw = serde_json::to_string(data).map_err(|_| AttachmentError::Encode)?;
            Ok([("claim".into(), Tag::String(raw.as_str().into()))].into())
        },
        decode: |data: &Compound| {
            let Some(Tag::String(raw)) = data.get(&"claim".into()) else {
                return Err(AttachmentError::Decode);
            };
            let claim: Claim = serde_json::from_str(&raw.to_string_lossy())
                .map_err(|_| AttachmentError::Decode)?;
            if claim.2.len() > MAX_TRUSTED {
                return Err(AttachmentError::Decode);
            }
            Ok(claim)
        },
    }),
    copy_on_death: false,
    sync: false,
};

fn holder([x, _, z]: [i32; 3]) -> Holder {
    Holder::Chunk([x.div_euclid(16), z.div_euclid(16)])
}

pub fn block(position: [f64; 3]) -> [i32; 3] {
    position.map(|value| value.floor() as i32)
}

pub fn in_spawn(host: &dyn Host, dimension: &str, pos: [i32; 3]) -> bool {
    if dimension != OVERWORLD {
        return false;
    }
    let Some(spawn) = host
        .level(OVERWORLD)
        .and_then(|level| level.respawn_data(host))
    else {
        return true;
    };
    (pos[0] - spawn.pos[0])
        .abs()
        .max((pos[2] - spawn.pos[2]).abs())
        <= SPAWN_RADIUS
}

pub fn permits(
    host: &mut dyn ServerHost,
    dimension: &str,
    pos: [i32; 3],
    actor: Option<u128>,
) -> bool {
    if in_spawn(host, dimension, pos) {
        return false;
    }
    match CLAIM.get_existing(host, holder(pos)) {
        Ok(None) => true,
        Ok(Some((owner, _, trusted))) => actor.is_some_and(|id| {
            let id = format!("{id:032x}");
            owner == id || trusted.contains(&id)
        }),
        Err(_) => false,
    }
}

pub fn actor_position(host: &dyn ServerHost, actor: u128) -> Option<Position> {
    current_position(host, host.player(actor)?)
}

pub fn entity_position(host: &dyn Host, actor: u32) -> Option<(EntityRef, String, [i32; 3])> {
    let entity = host.entity(actor)?;
    let position = block(entity.position(host)?);
    let dimension = entity.level(host)?.dimension().id(host)?;
    Some((entity, dimension, position))
}

pub fn command(
    host: &mut dyn ServerHost,
    player: PlayerRef,
    root: &str,
    value: Option<&CommandArgumentValue>,
) -> String {
    let Some((dimension, position, _)) = current_position(host, player) else {
        return "Не удалось определить чанк.".into();
    };
    let position = block(position);
    if in_spawn(host, &dimension, position) {
        return "Это защищённая территория спавна.".into();
    }
    let holder = holder(position);
    let identity = format!("{:032x}", player.uuid());
    let Ok(current) = CLAIM.get_existing(host, holder) else {
        return "Данные привата недоступны.".into();
    };
    if root == "claiminfo" {
        return current.map_or_else(
            || "Чанк свободен.".into(),
            |(_, name, _)| format!("Владелец чанка · {name}."),
        );
    }
    if root == "claim" {
        if current.is_some() {
            return "На этот чанк уже оформлен приват.".into();
        }
        let name = player.name(host).unwrap_or_default();
        return match CLAIM.set(host, holder, (identity, name, Vec::new())) {
            Ok(()) => "Чанк защищён.".into(),
            Err(_) => "Не удалось создать приват.".into(),
        };
    }
    let Some(mut claim) = current else {
        return "На этом чанке пока нет привата.".into();
    };
    if claim.0 != identity {
        return "Управлять приватом может его владелец.".into();
    }
    if root == "unclaim" {
        return match CLAIM.remove(host, holder) {
            Ok(_) => "Приват снят.".into(),
            Err(_) => "Не удалось снять приват.".into(),
        };
    }
    let Some(CommandArgumentValue::Player(target)) = value else {
        return "Укажите игрока, который сейчас в игре.".into();
    };
    let target_id = format!("{:032x}", target.uuid());
    if target_id == identity {
        return "У владельца уже есть доступ.".into();
    }
    match root {
        "trust" => {
            if claim.2.contains(&target_id) {
                return "У игрока уже есть доступ.".into();
            }
            if claim.2.len() >= MAX_TRUSTED {
                return "В привате достигнут лимит участников.".into();
            }
            claim.2.push(target_id);
        }
        "untrust" => {
            let previous = claim.2.len();
            claim.2.retain(|id| id != &target_id);
            if claim.2.len() == previous {
                return "У игрока нет доступа к привату.".into();
            }
        }
        _ => unreachable!(),
    }
    match CLAIM.set(host, holder, claim) {
        Ok(()) if root == "trust" => "Доступ к чанку выдан.".into(),
        Ok(()) => "Доступ к чанку отозван.".into(),
        Err(_) => "Не удалось сохранить доступ.".into(),
    }
}
