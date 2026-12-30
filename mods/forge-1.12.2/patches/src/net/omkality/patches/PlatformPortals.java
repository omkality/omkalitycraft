package net.omkality.patches;

import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Map;
import net.minecraftforge.fml.common.Loader;
import net.minecraftforge.fml.relauncher.Side;

/** The two DJ2 single-block portals build at fixed heights. Validate before changing dimension. */
public final class PlatformPortals {
    private static final String XU = "com.rwtema.extrautils2.";
    private static final String SV = "me.modmuss50.svw.";
    private static final ThreadLocal<PlatformPortals> CURRENT = new ThreadLocal<>();
    private static Constructor<?> position, text;
    private static Field provider, playerWorld, yaw, speedX, speedY, speedZ, width, height;
    private static Method dimension, border, minX, maxX, minZ, maxZ, state, block, tile, air, full, defaultState;
    private static Method x, y, z, transfer, move, status, data, read, write, spawn, bed;
    private static Class<?> deepBlock, deepTile, deepTeleporter, baseTeleporter, voidTeleporter;
    private static Object deepType, property, voidBlock;
    private static Field pending, entryType, entryPos, baseWorld, voidWorld, voidPos;
    private static Method readType, find, build;
    private static int deepId, voidId;

    private final Object player, teleporter, world, source;
    private final int src, dst;
    private final boolean deep;
    private final Bounds from, to;
    private final String key;
    private final Pos entry;
    private Pos end;
    private boolean create, placed, fallback;

    public static void install() throws Exception {
        Class<?> w = Class.forName("net.minecraft.world.World");
        Class<?> p = Class.forName("net.minecraft.util.math.BlockPos");
        Class<?> s = Class.forName("net.minecraft.block.state.IBlockState");
        Class<?> e = Class.forName("net.minecraft.entity.Entity");
        Class<?> actor = Class.forName("net.minecraft.entity.player.EntityPlayer");
        Class<?> serverPlayer = Class.forName("net.minecraft.entity.player.EntityPlayerMP");
        transfer = Class.forName("net.minecraft.server.management.PlayerList").getMethod(
            "transferPlayerToDimension", serverPlayer, int.class, Class.forName("net.minecraft.world.Teleporter"));
        provider = w.getField("field_73011_w");
        dimension = provider.getType().getMethod("getDimension");
        border = w.getMethod("func_175723_af");
        Class<?> b = border.getReturnType();
        minX = b.getMethod("func_177726_b");
        minZ = b.getMethod("func_177736_c");
        maxX = b.getMethod("func_177728_d");
        maxZ = b.getMethod("func_177733_e");
        state = w.getMethod("func_180495_p", p);
        block = s.getMethod("func_177230_c");
        full = s.getMethod("func_185913_b");
        defaultState = Class.forName("net.minecraft.block.Block").getMethod("func_176223_P");
        tile = w.getMethod("func_175625_s", p);
        air = w.getMethod("func_175623_d", p);
        spawn = w.getMethod("func_175694_M");
        bed = actor.getMethod("getBedLocation", int.class);
        position = p.getConstructor(int.class, int.class, int.class);
        x = p.getMethod("func_177958_n");
        y = p.getMethod("func_177956_o");
        z = p.getMethod("func_177952_p");
        playerWorld = e.getField("field_70170_p");
        width = e.getField("field_70130_N");
        height = e.getField("field_70131_O");
        yaw = e.getField("field_70177_z");
        speedX = e.getField("field_70159_w");
        speedY = e.getField("field_70181_x");
        speedZ = e.getField("field_70179_y");
        move = e.getMethod("func_70012_b", double.class, double.class, double.class, float.class, float.class);
        text = Class.forName("net.minecraft.util.text.TextComponentString").getConstructor(String.class);
        status = actor.getMethod("func_146105_b", Class.forName("net.minecraft.util.text.ITextComponent"), boolean.class);
        data = e.getMethod("getEntityData");
        read = data.getReturnType().getMethod("func_74779_i", String.class);
        write = data.getReturnType().getMethod("func_74778_a", String.class, String.class);
        if (Loader.isModLoaded("simplevoidworld")) {
            VerifiedArtifacts.requireClass(SV + "blocks.BlockPortal", "simplevoidworld.1.2.0.9");
            voidId = Class.forName(SV + "Config").getField("dimID").getInt(null);
            voidBlock = Class.forName(SV + "SimpleVoidWorld").getField("portal").get(null);
            voidTeleporter = Class.forName(SV + "world.WorldTeleporter");
            voidWorld = field(voidTeleporter, "field_85192_a");
            voidPos = field(voidTeleporter, "pos");
        }
        if (Loader.isModLoaded("extrautils2")) {
            VerifiedArtifacts.requireClass(XU + "blocks.BlockTeleporter$EventHandler", "extrautils2.1.9.9");
            deepBlock = Class.forName(XU + "blocks.BlockTeleporter");
            deepTile = Class.forName(XU + "tile.TileTeleporter");
            Class<?> type = Class.forName(XU + "blocks.BlockTeleporter$Type");
            Class<?> trigger = Class.forName(XU + "blocks.BlockTeleporter$TeleportingEntityEntry");
            deepType = type.getField("DEEP_DARK").get(null);
            deepId = (int) type.getMethod("getDestinationID").invoke(deepType);
            property = deepBlock.getField("property_type").get(null);
            readType = s.getMethod("func_177229_b", Class.forName("net.minecraft.block.properties.IProperty"));
            pending = deepBlock.getField("teleportingEntities");
            entryType = field(trigger, "type");
            entryPos = field(trigger, "pos");
            baseTeleporter = Class.forName(XU + "dimensions.TeleporterBase");
            deepTeleporter = Class.forName(XU + "dimensions.deep_dark.TeleporterDeepDark");
            baseWorld = field(baseTeleporter, "field_85192_a");
            find = baseTeleporter.getMethod("findTeleporterDest", p, type);
            build = deepTeleporter.getMethod("func_85188_a", e);
        }
        PlatformClaims.install();
    }

    private static Field field(Class<?> owner, String name) throws Exception {
        Field result = owner.getDeclaredField(name);
        result.setAccessible(true);
        return result;
    }

    private PlatformPortals(Object player, Object teleporter, boolean deep, int dst, Object origin) throws Exception {
        this.player = player;
        this.teleporter = teleporter;
        this.deep = deep;
        this.dst = dst;
        this.source = playerWorld.get(player);
        this.src = (int) dimension.invoke(provider.get(source));
        this.world = (deep ? baseWorld : voidWorld).get(teleporter);
        this.from = new Bounds(source);
        this.to = new Bounds(world);
        this.entry = new Pos(origin);
        this.key = deep ? "OmkPlatform1.DeepDark" : "OmkPlatform1.SimpleVoid";
    }

    public static void transfer(Object list, Object player, int dst, Object teleporter, boolean deep) throws Exception {
        Object origin;
        if (deep) {
            Object map = ((Map<?, ?>)pending.get(null)).get(Side.SERVER);
            Object trigger = map == null ? null : ((Map<?, ?>)map).get(player);
            if (trigger == null) return;
            if (entryType.get(trigger) != deepType) {
                transfer.invoke(list, player, dst, teleporter);
                return;
            }
            if (teleporter.getClass() != (dst == 0 ? baseTeleporter : deepTeleporter)) return;
            origin = entryPos.get(trigger);
        } else {
            if (teleporter.getClass() != voidTeleporter) return;
            origin = voidPos.get(teleporter);
        }
        PlatformPortals route = new PlatformPortals(player, teleporter, deep, dst, origin);
        if (!route.plan()) {
            status.invoke(player, text.newInstance("Нет безопасного выхода. Проверь место над порталом или перенеси его."), true);
            return;
        }
        PlatformPortals old = CURRENT.get();
        CURRENT.set(route);
        try {
            transfer.invoke(list, player, dst, teleporter);
            if (route.placed && !route.fallback && (route.src == 0 || dst == 0) && playerWorld.get(player) == route.world
                    && route.portal(route.world, route.end) && route.portal(route.source, route.entry)) {
                write.invoke(data.invoke(player), route.key, dst + "/" + route.end + "/" + route.src + "/" + route.entry);
            }
        } finally {
            if (old == null) CURRENT.remove();
            else CURRENT.set(old);
        }
    }

    private boolean plan() throws Exception {
        int away = deep ? deepId : voidId;
        if (away == 0 || (int)dimension.invoke(provider.get(world)) != dst || src == dst
                || (dst == 0 ? src != away : dst != away) || !from.inside(entry, 0)
                || !portal(source, entry) || width.getFloat(player) > 1 || height.getFloat(player) > 2) return false;
        Pos saved = link();
        if (saved != null && to.inside(saved, 0) && portal(world, saved)) {
            end = saved;
            return clear(end);
        }
        Pos mapped = new Pos(from.convertX(entry.x, to), deep ? 179 : 64, from.convertZ(entry.z, to));
        if (dst == 0) {
            // Legacy portals were placed at the original unscaled X/Z.
            if (saved == null) {
                end = column(entry);
                if (end == null) end = column(mapped);
            }
            if (end != null) return clear(end);
            fallback = true;
            Object home = bed.invoke(player, 0);
            if (home != null && to.inside(new Pos(home), 0)
                    && "minecraft:bed".equals(PortalFrame.registryName(block.invoke(state.invoke(world, home))))) {
                end = safeGround(new Pos(home));
            }
            if (end == null) end = safeGround(new Pos(spawn.invoke(world)));
            return end != null;
        }
        if (!to.inside(mapped, 0)) return false;
        Pos old = new Pos(entry.x, mapped.y, entry.z);
        if (src == 0 && to.inside(old, 0) && portal(world, old)) end = old;
        else if (deep) {
            Object hit = find.invoke(teleporter, new Pos(mapped.x, entry.y, mapped.z).block(), deepType);
            if (hit != null) end = new Pos(hit);
        } else if (portal(world, mapped)) end = mapped;
        if (end != null) return to.inside(end, 0) && portal(world, end) && clear(end);
        // The native Nether builder multiplies both axes by eight after Forge.
        // Never feed that path the footprint checked for ordinary construction.
        if (deep && src == -1) return false;
        if (!to.inside(mapped, 3) || !PlatformClaims.free(dst, mapped.x, mapped.z)) return false;
        end = mapped;
        create = true;
        if (canBuild()) return true;
        if (!deep) return false;
        // An ore vein or an open cavity can interrupt the ceiling. Remain in the native ±8 search.
        for (int dx = -8; dx <= 8; dx += 8) for (int dz = -8; dz <= 8; dz += 8) {
            if (dx == 0 && dz == 0) continue;
            end = new Pos(mapped.x + dx, mapped.y, mapped.z + dz);
            if (canBuild()) return true;
        }
        return false;
    }

    private Pos link() throws Exception {
        String value = (String)read.invoke(data.invoke(player), key);
        String prefix = src + "/" + entry + "/" + dst + "/";
        if (value.length() > 96 || !value.startsWith(prefix)) return null;
        String[] parts = value.substring(prefix.length()).split("/", -1);
        if (parts.length != 3) return null;
        try {
            return new Pos(Integer.parseInt(parts[0]), Integer.parseInt(parts[1]), Integer.parseInt(parts[2]));
        } catch (NumberFormatException ignored) {
            return null;
        }
    }

    private boolean portal(Object w, Pos pos) throws Exception {
        Object at = pos.block();
        Object s = state.invoke(w, at);
        Object b = block.invoke(s);
        if (!deep) return b == voidBlock;
        return deepBlock.isInstance(b) && readType.invoke(s, property) == deepType && deepTile.isInstance(tile.invoke(w, at));
    }

    private Pos column(Pos point) throws Exception {
        if (!to.inside(point, 0)) return null;
        Pos found = null;
        for (int h = 0; h <= 253; h++) {
            Pos p = new Pos(point.x, h, point.z);
            if (!portal(world, p)) continue;
            if (found != null || !clear(p)) return null;
            found = p;
        }
        return found;
    }

    private boolean clear(Pos floor) throws Exception {
        Object feet = floor.at(0, 1, 0);
        // XU2 schedules a harmless torch immediately above a fresh Deep Dark portal.
        boolean open = (boolean)air.invoke(world, feet) || (deep && "minecraft:torch".equals(
            PortalFrame.registryName(block.invoke(state.invoke(world, feet)))));
        return open && (boolean)air.invoke(world, floor.at(0, 2, 0));
    }

    private Pos safeGround(Pos p) throws Exception {
        for (int r = 0; r <= 2; r++) for (int dx = -r; dx <= r; dx++) for (int dz = -r; dz <= r; dz++) {
            if (Math.max(Math.abs(dx), Math.abs(dz)) != r) continue;
            Pos floor = new Pos(p.x + dx, p.y - 1, p.z + dz);
            if (!to.inside(floor, 0) || !clear(floor)) continue;
            Object surface = state.invoke(world, floor.block());
            String id = PortalFrame.registryName(block.invoke(surface));
            if ((boolean)full.invoke(surface) && id.startsWith("minecraft:") && !id.contains("leaves")
                    && !id.contains("ice") && !id.equals("minecraft:magma") && !id.equals("minecraft:cactus")) return floor;
        }
        return null;
    }

    private boolean canBuild() throws Exception {
        if (!to.inside(end, 3) || !PlatformClaims.free(dst, end.x, end.z)) return false;
        // Finish generating every touched chunk before inspecting any of its neighbors.
        for (int dx = -3; dx <= 3; dx += 6) for (int dz = -3; dz <= 3; dz += 6) {
            state.invoke(world, end.at(dx, 0, dz));
        }
        for (int dx = -3; dx <= 3; dx++) for (int dz = -3; dz <= 3; dz++) {
            for (int dy = deep ? -6 : 0; dy <= (deep ? 5 : 2); dy++) {
                Object at = end.at(dx, dy, dz);
                Object s = state.invoke(world, at);
                Object b = block.invoke(s);
                String id = PortalFrame.registryName(b);
                // Only solid, unopened native ceiling or untouched void is eligible.
                if (deep ? !("minecraft:stone".equals(id) || "minecraft:cobblestone".equals(id))
                        : !"minecraft:air".equals(id)) return false;
                if (s != defaultState.invoke(b)) return false;
                if (tile.invoke(world, at) != null) return false;
            }
        }
        return true;
    }

    /** The native delayed torch tick is a separate write, after the player has already arrived. */
    public static boolean allowTorch(Object world, Object point, Object current) throws Exception {
        if (readType == null) return false;
        if (readType.invoke(current, property) != deepType) return true;
        Pos pos = new Pos(point);
        if ((int)dimension.invoke(provider.get(world)) != deepId || !new Bounds(world).inside(pos, 0)
                || !PlatformClaims.free(deepId, pos.x, pos.z)) return false;
        Object target = pos.at(0, 1, 0);
        return "minecraft:air".equals(PortalFrame.registryName(block.invoke(state.invoke(world, target))))
            && tile.invoke(world, target) == null;
    }

    /** Only the exact native instance in this synchronous transfer may consume the planned landing. */
    public static boolean land(Object teleporter, Object player) throws Exception {
        PlatformPortals route = CURRENT.get();
        if (route == null || route.player != player || route.teleporter != teleporter) return false;
        Pos p = route.end;
        if (route.create) {
            if (!route.deep) {
                voidPos.set(teleporter, p.block());
                route.placed = true;
                return false; // Native Simple Void construction now uses the checked BlockPos.
            }
            route.moveTo(p);
            build.invoke(teleporter, player); // Native XU2 chamber, no unbounded second search.
        }
        route.moveTo(p);
        route.placed = true;
        return true;
    }

    private void moveTo(Pos p) throws Exception {
        move.invoke(player, p.x + .5, p.y + 1.0, p.z + .5, yaw.getFloat(player), 0F);
        speedX.setDouble(player, 0);
        speedY.setDouble(player, 0);
        speedZ.setDouble(player, 0);
    }

    private static final class Bounds {
        final double left, right, north, south;
        Bounds(Object w) throws Exception {
            Object b = border.invoke(w);
            left = (double)minX.invoke(b);
            right = (double)maxX.invoke(b);
            north = (double)minZ.invoke(b);
            south = (double)maxZ.invoke(b);
        }
        boolean inside(Pos p, int radius) {
            return p.y >= 0 && p.y <= 253 && p.x >= left + radius && p.x + 1.0 <= right - radius
                && p.z >= north + radius && p.z + 1.0 <= south - radius;
        }
        int convertX(int value, Bounds to) {
            return (int)Math.floor(PortalScale.convert(value + .5, left, right, to.left, to.right));
        }
        int convertZ(int value, Bounds to) {
            return (int)Math.floor(PortalScale.convert(value + .5, north, south, to.north, to.south));
        }
    }

    private static final class Pos {
        final int x, y, z;
        Pos(int x, int y, int z) { this.x = x; this.y = y; this.z = z; }
        Pos(Object p) throws Exception {
            this((int)PlatformPortals.x.invoke(p), (int)PlatformPortals.y.invoke(p), (int)PlatformPortals.z.invoke(p));
        }
        Object block() throws Exception { return at(0, 0, 0); }
        Object at(int dx, int dy, int dz) throws Exception { return position.newInstance(x + dx, y + dy, z + dz); }
        @Override public String toString() { return x + "/" + y + "/" + z; }
    }

}
