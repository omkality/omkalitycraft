"""Reconcile player quotas with the claims saved in Horizon's Anvil chunks."""

import gzip
import json
import re
from uuid import UUID

from omk.owner.admin import AdminError
from omk.owner.reset_playerdata import MAX_EDITS, PLAYER_FILE, compressed_nbt
from omk.shared.fs import regular
from omk.shared.nbt import Tag, read_nbt, write_nbt
from omk.worlds.forge112_regions import read_chunk_payload, read_region_locations, value

ATTACHMENTS = "horizon:attachments"
MOD = "omk_utilities"
QUOTA = "claim_quota"


def _compound(data, key):
    return value(data, key, 10) if key in data else {}


def _mod_data(data):
    return _compound(_compound(data, ATTACHMENTS), MOD)


def _quota(data):
    owned = _mod_data(data)
    if QUOTA not in owned:
        return {}
    payload = value(value(owned, QUOTA, 10), "value", 10)
    chunks = json.loads(value(payload, "chunks", 8))
    if not isinstance(chunks, dict):
        raise ValueError("Invalid Horizon claim quota")
    return chunks


def _with_quota(data, chunks):
    attachments = _compound(data, ATTACHMENTS)
    payload = Tag(8, json.dumps(chunks, separators=(",", ":"), sort_keys=True))
    quota = Tag(10, {"value": Tag(10, {"chunks": payload}), "copy_on_death": Tag(1, 1)})
    owned = _compound(attachments, MOD) | {QUOTA: quota}
    return data | {ATTACHMENTS: Tag(10, attachments | {MOD: Tag(10, owned)})}


def without_dimension(data, dimension):
    """Release quota for chunks removed with a Horizon dimension."""
    try:
        chunks = _quota(data)
        if dimension not in chunks:
            return data
        del chunks[dimension]
        return _with_quota(data, chunks)
    except TypeError, ValueError:
        raise AdminError("Не удалось прочитать квоту приватов Horizon.") from None


def _world_claims(world):
    claims = {}
    dimensions = world / "dimensions"
    for path in sorted(dimensions.glob("*/*/**/region/r.*.mca")):
        match = re.fullmatch(r"r\.(-?\d+)\.(-?\d+)\.mca", path.name)
        if not match or not regular(path, world):
            raise ValueError("Invalid Horizon region")
        rx, rz = map(int, match.groups())
        namespace, *name = path.parent.parent.relative_to(dimensions).parts
        dimension = f"{namespace}:{'/'.join(name)}"
        with path.open("rb") as stream:
            locations = read_region_locations(stream, path.stat().st_size)
            for slot, location in locations.items():
                _, data, _ = read_chunk_payload(stream, location)
                owned = _mod_data(data)
                if "claim" not in owned:
                    continue
                cx, cz = rx * 32 + slot % 32, rz * 32 + slot // 32
                if (value(data, "xPos", 3), value(data, "zPos", 3)) != (cx, cz):
                    raise ValueError("Horizon claim coordinates differ from the region")
                payload = value(value(owned, "claim", 10), "value", 10)
                owner, _, _ = json.loads(value(payload, "claim", 8))
                claims.setdefault(UUID(owner).hex, {}).setdefault(dimension, []).append(
                    [cx, cz]
                )
    return claims


def rebuild_player_quotas(world):
    """Plan quota edits on a saved, stable world. Player and chunk files are read-only."""
    claims = _world_claims(world)
    players = world / "players/data"
    paths = sorted(players.iterdir()) if players.is_dir() else []
    seen = set()
    total = 0
    edits = []
    for path in paths:
        if not PLAYER_FILE.fullmatch(path.name):
            continue
        owner = UUID(path.name[:36]).hex
        if path.name.endswith(".dat"):
            seen.add(owner)
        label, data = compressed_nbt(path, world)
        chunks = {
            key: sorted(positions) for key, positions in claims.get(owner, {}).items()
        }
        if _quota(data) == chunks:
            continue
        revised = _with_quota(data, chunks)
        raw = write_nbt(label, revised)
        if read_nbt(raw) != (label, revised):
            raise ValueError("Horizon quota NBT failed verification")
        payload = gzip.compress(raw, compresslevel=1, mtime=0)
        total += len(payload)
        if total > MAX_EDITS:
            raise ValueError("Horizon player quotas exceed the edit budget")
        edits.append((path, payload))
    if claims.keys() - seen:
        raise ValueError("A Horizon claim owner is missing saved player data")
    return edits
