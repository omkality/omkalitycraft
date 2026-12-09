"""Stage the changed login and respawn positions in modern Minecraft saves."""

import gzip
import re
import zlib
from functools import cache

from omk.backups.backup_archive import regular_file
from omk.owner.admin import AdminError
from omk.shared.fs import regular, resolved
from omk.shared.nbt import MAX_BYTES, Tag, read_nbt, write_nbt

OVERWORLD = "minecraft:overworld"
PLAYER_FILE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.dat(?:_old)?")
SPAWN_FIELDS = (
    "SpawnDimension",
    "SpawnX",
    "SpawnY",
    "SpawnZ",
    "SpawnForced",
    "SpawnAngle",
)
MAX_EDITS = 32 * 1024**2


def compressed_nbt(path, root, *, max_bytes=MAX_BYTES):
    """Read an unlinked, bounded gzip NBT file without exposing player contents."""
    try:
        if not regular(path, root) or regular_file(path) > max_bytes:
            raise ValueError("Invalid NBT path")
        with gzip.open(path, "rb") as stream:
            return read_nbt(stream.read(max_bytes + 1), max_bytes=max_bytes)
    except OSError, EOFError, ValueError, zlib.error:
        raise AdminError(
            "Не удалось безопасно прочитать сохранение Minecraft."
        ) from None


def _dimension(data, field, fallback=None):
    value = data.get(field)
    if value is None:
        return fallback
    if value.kind != 8:
        raise AdminError("Неизвестный формат измерения в сохранении игрока.")
    return value.value


def _changes(data, dimension, landing):
    old_dimension = _dimension(data, "Dimension", OVERWORLD)
    result = dict(data)
    if old_dimension == dimension:
        x, y, z = landing()
        for key in ("RootVehicle", "Riding", "enteredNetherPosition"):
            result.pop(key, None)
        result.update(
            Dimension=Tag(8, OVERWORLD),
            Pos=Tag(9, (6, [Tag(6, v) for v in (x + 0.5, float(y), z + 0.5)])),
            Motion=Tag(9, (6, [Tag(6, 0.0) for _ in range(3)])),
            FallDistance=Tag(5, 0.0),
            fall_distance=Tag(6, 0.0),
            OnGround=Tag(1, 1),
            PortalCooldown=Tag(3, 300),
            Fire=Tag(2, 0),
        )
    respawn = data.get("respawn")
    if respawn is not None:
        if respawn.kind != 10:
            raise AdminError("Неизвестный формат точки возрождения игрока.")
        if _dimension(respawn.value, "dimension", old_dimension) == dimension:
            result.pop("respawn")
    if _dimension(data, "SpawnDimension", old_dimension) == dimension:
        for key in SPAWN_FIELDS:
            result.pop(key, None)
    return result


def player_edits(world, relative, dimension, select_landing, *, revise=None):
    """Keep untouched files identical and return only the changed compressed payloads."""
    folder = world / relative
    if resolved(folder) != folder or (folder.exists() and not folder.is_dir()):
        raise AdminError("Некорректная папка сохранений игроков.")
    if not folder.exists():
        return
    landing = cache(select_landing)
    total = 0
    for path in sorted(folder.iterdir()):
        if not PLAYER_FILE.fullmatch(path.name):
            continue
        label, data = compressed_nbt(path, world)
        revised = _changes(data, dimension, landing)
        if revise is not None:
            revised = revise(revised, dimension)
        if revised == data:
            continue
        content = write_nbt(label, revised)
        if read_nbt(content) != (label, revised):
            raise AdminError("Не удалось проверить сохранение после переноса игрока.")
        payload = gzip.compress(content, compresslevel=1, mtime=0)
        total += len(payload)
        if total > MAX_EDITS:
            raise AdminError("Сохранения игроков превышают лимит операции.")
        yield path, payload
