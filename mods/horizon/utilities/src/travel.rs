//! Landing checks and bounded random travel on already generated terrain.

use mod_api::{ChunkRef, Heightmap, LevelRef, ServerHost, TicketController};

use super::{Position, protection};

const AIR: &[&str] = &["minecraft:air", "minecraft:cave_air", "minecraft:void_air"];
const MIN_RTP_DISTANCE: u32 = 256;
const MAX_RTP_DISTANCE: u32 = 2_000;
const SOLID: &[&str] = &[
    "minecraft:grass_block",
    "minecraft:dirt",
    "minecraft:stone",
    "minecraft:cobblestone",
    "minecraft:sandstone",
    "minecraft:deepslate",
    "minecraft:stone_bricks",
    "minecraft:oak_planks",
    "minecraft:spruce_planks",
    "minecraft:sand",
    "minecraft:gravel",
];

fn terrain(host: &dyn ServerHost, level: LevelRef, [x, y, z]: [i32; 3]) -> bool {
    let names = |height| {
        level
            .block_state(host, [x, height, z])
            .and_then(|state| host.block_state_string(state))
    };
    let Some([left, top, right, bottom]) = level.world_border(host) else {
        return false;
    };
    let fx = f64::from(x) + 0.5;
    let fz = f64::from(z) + 0.5;
    left + 1.0 <= fx
        && fx <= right - 1.0
        && top + 1.0 <= fz
        && fz <= bottom - 1.0
        && names(y - 1)
            .is_some_and(|name| SOLID.contains(&name.split('[').next().unwrap_or_default()))
        && names(y).is_some_and(|name| AIR.contains(&name.as_str()))
        && names(y + 1).is_some_and(|name| AIR.contains(&name.as_str()))
}

fn position([x, y, z]: [i32; 3], rotation: [f32; 2]) -> Position {
    (
        protection::OVERWORLD.into(),
        [f64::from(x) + 0.5, f64::from(y), f64::from(z) + 0.5],
        rotation,
    )
}

pub fn spawn(host: &dyn ServerHost) -> Option<Position> {
    let level = host.level(protection::OVERWORLD)?;
    let spawn = level.respawn_data(host)?;
    let [x, y, z] = spawn.pos;
    let rotation = [spawn.yaw, spawn.pitch];
    if terrain(host, level, [x, y, z]) {
        return Some(position([x, y, z], rotation));
    }
    // The recorded world spawn can be above water. Use a nearby dry column.
    let directions = [
        (1, 0),
        (0, 1),
        (-1, 0),
        (0, -1),
        (1, 1),
        (-1, 1),
        (-1, -1),
        (1, -1),
    ];
    let columns = [1, 3, 6, 12, 24, 48, 80]
        .into_iter()
        .flat_map(|radius| {
            directions
                .into_iter()
                .map(move |(dx, dz)| (x + dx * radius, z + dz * radius))
        })
        .collect::<Vec<_>>();
    let heights = host
        .surface_heights(
            protection::OVERWORLD,
            &columns,
            Heightmap::MotionBlockingNoLeaves,
        )
        .ok()?;
    columns
        .into_iter()
        .zip(heights)
        .find_map(|((x, z), height)| {
            let point = [x, height?, z];
            terrain(host, level, point).then(|| position(point, rotation))
        })
}

pub fn random(host: &mut dyn ServerHost, tick: u64, player: u128) -> Option<Position> {
    let level = host.level(protection::OVERWORLD)?;
    let center = level.respawn_data(host)?.pos;
    let candidates: Vec<_> = level
        .loaded_chunks(host)?
        .into_iter()
        .map(|chunk| {
            let [cx, cz] = chunk.pos();
            (cx * 16 + 8, cz * 16 + 8)
        })
        .filter(|(x, z)| in_rtp_range(center, *x, *z))
        .collect();
    if candidates.is_empty() {
        return None;
    }
    let seed = tick.wrapping_mul(0x9E3779B97F4A7C15) ^ (player as u64);
    let first = (seed as usize) % candidates.len();
    let columns: Vec<_> = candidates
        .iter()
        .cycle()
        .skip(first)
        .take(candidates.len().min(64))
        .copied()
        .collect();
    find_landing(host, level, columns)
}

fn find_landing(
    host: &mut dyn ServerHost,
    level: LevelRef,
    columns: Vec<(i32, i32)>,
) -> Option<Position> {
    let center = level.respawn_data(host)?.pos;
    let heights = host
        .surface_heights(
            protection::OVERWORLD,
            &columns,
            Heightmap::MotionBlockingNoLeaves,
        )
        .ok()?;
    for ((x, z), height) in columns.into_iter().zip(heights) {
        let Some(y) = height else { continue };
        let point = [x, y, z];
        if in_rtp_range(center, x, z)
            && terrain(host, level, point)
            && protection::permits(host, protection::OVERWORLD, point, None)
        {
            return Some(position(point, [0.0, 0.0]));
        }
    }
    None
}

fn in_rtp_range(center: [i32; 3], x: i32, z: i32) -> bool {
    let dx = x.abs_diff(center[0]);
    let dz = z.abs_diff(center[2]);
    dx.max(dz) <= MAX_RTP_DISTANCE
        && (MIN_RTP_DISTANCE.pow(2)..=MAX_RTP_DISTANCE.pow(2)).contains(&(dx * dx + dz * dz))
}

pub struct Search {
    pub expires: u64,
    chunks: Vec<ChunkRef>,
}

impl Search {
    pub fn start(
        host: &mut dyn ServerHost,
        controller: TicketController,
        player: u128,
        tick: u64,
    ) -> Option<Self> {
        let level = host.level(protection::OVERWORLD)?;
        let [x, _, z] = level.respawn_data(host)?.pos;
        let mut seed = tick.wrapping_mul(0x9E3779B97F4A7C15) ^ (player as u64);
        let [left, top, right, bottom] = level.world_border(host)?;
        let mut chunks = Vec::new();
        for quadrant in 0..4 {
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
            let span = MAX_RTP_DISTANCE - MIN_RTP_DISTANCE - 32;
            let distance = f64::from(MIN_RTP_DISTANCE + 16 + (seed >> 32) as u32 % span);
            let angle = (f64::from(quadrant) + f64::from(seed as u32) / 4294967296.0)
                * std::f64::consts::FRAC_PI_2;
            let target_x = x + (angle.cos() * distance).round() as i32;
            let target_z = z + (angle.sin() * distance).round() as i32;
            if !(left..right).contains(&f64::from(target_x))
                || !(top..bottom).contains(&f64::from(target_z))
            {
                continue;
            }
            let key = [target_x.div_euclid(16), target_z.div_euclid(16)];
            if let Some(chunk) = level.chunk_ref(host, key)
                && chunk.set_transient_forced(host, controller, player, true, false)
            {
                chunks.push(chunk);
            }
        }
        (!chunks.is_empty()).then_some(Self {
            expires: tick + 20 * 12,
            chunks,
        })
    }

    pub fn landing(&self, host: &mut dyn ServerHost) -> Option<Position> {
        let level = host.level(protection::OVERWORLD)?;
        let columns = self
            .chunks
            .iter()
            .filter(|chunk| chunk.loaded(host))
            .flat_map(|chunk| {
                let [cx, cz] = chunk.pos();
                [4, 8, 12]
                    .into_iter()
                    .map(move |d| (cx * 16 + d, cz * 16 + d))
            })
            .collect::<Vec<_>>();
        if columns.is_empty() {
            return None;
        }
        find_landing(host, level, columns)
    }

    pub fn release(self, host: &mut dyn ServerHost, controller: TicketController, player: u128) {
        for chunk in self.chunks {
            chunk.set_transient_forced(host, controller, player, false, false);
        }
    }
}
