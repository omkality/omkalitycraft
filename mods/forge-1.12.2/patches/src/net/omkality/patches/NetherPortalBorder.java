package net.omkality.patches;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Map;
import net.minecraftforge.fml.common.Loader;
import org.spongepowered.asm.mixin.injection.invoke.arg.Args;

/** Search from the source frame and restrict native exits to the destination border. */
public final class NetherPortalBorder {
    public enum Kind { NETHER, DIVINE, ATUM, AETHER, OTHER }

    // A new portal can be built 16 blocks from the search center. The larger
    // inset also keeps the subsequent native search and a full frame inside.
    private static final double FALLBACK_INSET = 128 + 21 + 3;
    private static final double COLUMN_INSET = 3;
    private static final ThreadLocal<Search> CURRENT = new ThreadLocal<>();
    private static final ThreadLocal<Origin> ORIGIN = new ThreadLocal<>();

    private static Field destination, provider, divinePortal;
    private static Field entityX, entityY, entityZ, width, height, yaw, motionX, motionY, motionZ;
    private static Method dimension, movementFactor, worldBorder, minX, minZ, maxX, maxZ;
    private static Method findExisting, setPosition, entityExit, playerExit;
    private static Method blockX, blockZ, entityPos, packedPos;
    private static final ThreadLocal<Long> VETHEA_HOME = new ThreadLocal<>();
    private static Class<?> vanilla, divine, atum, aether;
    private static Field portalSpawn;

    public static void install() throws Exception {
        Class<?> teleporter = Class.forName("net.minecraft.world.Teleporter");
        Class<?> world = Class.forName("net.minecraft.world.World");
        Class<?> border = Class.forName("net.minecraft.world.border.WorldBorder");
        Class<?> entity = Class.forName("net.minecraft.entity.Entity");
        Class<?> network = Class.forName("net.minecraft.network.NetHandlerPlayServer");
        Class<?> blockPos = Class.forName("net.minecraft.util.math.BlockPos");
        entityPos = entity.getMethod("func_180425_c");
        packedPos = blockPos.getMethod("func_177986_g");
        PortalFrame.install(world, blockPos);
        PlatformPortals.install();
        PortalReturn.install(entity);
        OtherPortalRoutes.install();
        vanilla = teleporter;
        destination = field(teleporter, "field_85192_a");
        provider = world.getField("field_73011_w");
        dimension = provider.getType().getMethod("getDimension");
        movementFactor = provider.getType().getMethod("getMovementFactor");
        worldBorder = world.getMethod("func_175723_af");
        minX = border.getMethod("func_177726_b");
        minZ = border.getMethod("func_177736_c");
        maxX = border.getMethod("func_177728_d");
        maxZ = border.getMethod("func_177733_e");
        entityX = entity.getField("field_70165_t");
        entityY = entity.getField("field_70163_u");
        entityZ = entity.getField("field_70161_v");
        width = entity.getField("field_70130_N");
        height = entity.getField("field_70131_O");
        yaw = entity.getField("field_70177_z");
        motionX = entity.getField("field_70159_w");
        motionY = entity.getField("field_70181_x");
        motionZ = entity.getField("field_70179_y");
        findExisting = teleporter.getMethod("func_180620_b", entity, float.class);
        setPosition = entity.getMethod("func_70107_b", double.class, double.class, double.class);
        entityExit = exitMethod(entity, "func_70012_b");
        playerExit = exitMethod(network, "func_147364_a");
        blockX = blockPos.getMethod("func_177958_n");
        blockZ = blockPos.getMethod("func_177952_p");
        if (Loader.isModLoaded("divinerpg")) {
            String type = "divinerpg.utils.DivineTeleporter";
            VerifiedArtifacts.requireClass(type, "divinerpg.1.7.1");
            divine = Class.forName(type);
            divinePortal = field(divine, "portal");
        }
        if (Loader.isModLoaded("atum")) {
            String type = "com.teammetallurgy.atum.world.teleporter.AtumTeleporter";
            VerifiedArtifacts.requireClass(type, "atum.2.0.20");
            atum = Class.forName(type);
        }
        if (Loader.isModLoaded("aether_legacy")) {
            String type = "com.gildedgames.the_aether.world.TeleporterAether";
            VerifiedArtifacts.requireClass(type, "aether_legacy.1.5.4.1");
            aether = Class.forName(type);
            portalSpawn = field(aether, "portalSpawn");
        }
    }

    /** Snapshot only native frame transitions before Forge scales the entity position. */
    public static void capture(Object entity, Object source, Object target, Object teleporter)
            throws ReflectiveOperationException {
        clearOrigin();
        PortalReturn.reset();
        Class<?> type = teleporter.getClass();
        Kind kind = type == vanilla ? Kind.NETHER : type == divine ? Kind.DIVINE :
            type == atum ? Kind.ATUM : type == aether && portalSpawn.getBoolean(teleporter) ? Kind.AETHER : Kind.OTHER;
        int src = (int)dimension.invoke(provider.get(source)), dst = (int)dimension.invoke(provider.get(target));
        String portal = kind == Kind.OTHER ? OtherPortalRoutes.portal(teleporter, src, dst) : portalName(teleporter, kind);
        if (portal == null || (kind == Kind.NETHER && !((src == 0 && dst == -1) || (src == -1 && dst == 0)))) return;
        boolean horizontal = kind == Kind.ATUM || OtherPortalRoutes.horizontal(portal);
        boolean dream = "divinerpg:vethea_portal".equals(portal);
        double[] point = dream ? new double[] {entityX.getDouble(entity), entityY.getDouble(entity),
            entityZ.getDouble(entity)} : PortalFrame.center(source, portal,
            entityX.getDouble(entity), entityY.getDouble(entity), entityZ.getDouble(entity),
            width.getFloat(entity), height.getFloat(entity), horizontal);
        if (point == null || (dream && !PortalFrame.active(source, portal, point))) return;
        double scale = (double) movementFactor.invoke(provider.get(source))
            / (double) movementFactor.invoke(provider.get(target));
        if (Double.isFinite(scale) && scale > 0) {
            double x = point[0] * scale, z = point[2] * scale;
            Search to = new Search(target, entity);
            if (kind != Kind.NETHER && scale == 1.0) {
                Search from = new Search(source, entity);
                x = PortalScale.convert(x, from.minX, from.maxX, to.minX, to.maxX);
                z = PortalScale.convert(z, from.minZ, from.maxZ, to.minZ, to.maxZ);
            }
            // Vethea stores its own return point. Keep the original bed separate from the scaled search.
            if (dream) {
                VETHEA_HOME.set((Long)packedPos.invoke(entityPos.invoke(entity)));
                ORIGIN.set(new Origin(entity, target, kind, x, point[1], z));
                return;
            }
            double[] link = PortalReturn.begin(entity, target, src, dst, portal, horizontal, point);
            if (link != null && link[1] >= 0 && link[1] < 256 && to.inside(link[0], link[2], COLUMN_INSET)
                    && PortalFrame.active(target, portal, link)) {
                ORIGIN.set(new Origin(entity, target, kind, link[0], link[1], link[2]));
            } else {
                ORIGIN.set(new Origin(entity, target, kind, x, point[1], z));
            }
        }
    }

    /** Additional reviewed teleporters search from the coordinates set by Forge. */
    public static void beforePlacement(Object actor, Object world) throws ReflectiveOperationException {
        Origin origin = ORIGIN.get();
        if (origin != null && origin.entity == actor && origin.world == world && origin.kind == Kind.OTHER) {
            Search bounds = new Search(world, actor);
            setPosition.invoke(actor, inset(origin.x, bounds.minX, bounds.maxX), origin.y,
                inset(origin.z, bounds.minZ, bounds.maxZ));
        }
    }

    /** Keep a return address only for a completed transfer between actual portals. */
    public static void complete(Object entity, Object target) throws ReflectiveOperationException {
        clearOrigin();
        PortalReturn.finish(entity, target, entityX.getDouble(entity), entityY.getDouble(entity), entityZ.getDouble(entity));
    }

    private static void clearOrigin() {
        ORIGIN.remove();
        VETHEA_HOME.remove();
    }

    /** Consume the original position at the one DivineRPG bed write for this transfer. */
    public static long vetheaBed(long nativePosition) {
        Long home = VETHEA_HOME.get();
        VETHEA_HOME.remove();
        return home == null ? nativePosition : home;
    }

    private static String portalName(Object teleporter, Kind kind) throws ReflectiveOperationException {
        switch (kind) {
        case NETHER: return "minecraft:portal";
        case ATUM: return "atum:portal";
        case AETHER: return "aether_legacy:aether_portal";
        case DIVINE:
            String name = PortalFrame.registryName(divinePortal.get(teleporter));
            switch (name) {
            case "divinerpg:eden_portal":
            case "divinerpg:wildwood_portal":
            case "divinerpg:apalachia_portal":
            case "divinerpg:skythern_portal":
            case "divinerpg:mortum_portal":
            case "divinerpg:iceika_portal":
                return name;
            default:
                return null;
            }
        default: throw new AssertionError(kind);
        }
    }

    private static Field field(Class<?> owner, String name) throws ReflectiveOperationException {
        Field found = owner.getDeclaredField(name);
        found.setAccessible(true);
        return found;
    }

    private static Method exitMethod(Class<?> owner, String name) throws ReflectiveOperationException {
        return owner.getMethod(name, double.class, double.class, double.class, float.class, float.class);
    }

    public static boolean find(Object teleporter, Object entity, float rotation,
                               Kind kind) throws ReflectiveOperationException {
        Object world = destination.get(teleporter);
        int id = (int) dimension.invoke(provider.get(world));
        boolean guarded = kind == Kind.NETHER ? id == 0 || id == -1 : portalName(teleporter, kind) != null;
        if (!guarded) {
            return nativeSearch(teleporter, entity, rotation, null);
        }
        Search search = new Search(world, entity);
        Origin origin = ORIGIN.get();
        if (origin != null && origin.entity == entity && origin.world == world && origin.kind == kind) {
            clearOrigin();
            setPosition.invoke(entity, project(origin.x, search.minX, search.maxX), origin.y,
                project(origin.z, search.minZ, search.maxZ));
            search = new Search(world, entity);
        }
        if (search.inside(search.x, search.z, FALLBACK_INSET)) {
            return nativeSearch(teleporter, entity, rotation, null);
        }
        if (scan(teleporter, entity, rotation, search)) {
            return true;
        }
        double x = inset(search.x, search.minX, search.maxX);
        double z = inset(search.z, search.minZ, search.maxZ);
        if (x == search.x && z == search.z) {
            return false;
        }
        setPosition.invoke(entity, x, search.y, z);
        return scan(teleporter, entity, rotation, new Search(world, entity));
    }

    private static boolean scan(Object teleporter, Object entity, float rotation,
                                Search search) throws ReflectiveOperationException {
        float previousYaw = yaw.getFloat(entity);
        double vx = motionX.getDouble(entity);
        double vy = motionY.getDouble(entity);
        double vz = motionZ.getDouble(entity);
        boolean found = nativeSearch(teleporter, entity, rotation, search);
        if (!search.rejected) {
            return found;
        }
        // Native selection already rotated the velocity before publishing the exit.
        if (search.cache != null) search.cache.remove(search.key);
        yaw.setFloat(entity, previousYaw);
        motionX.setDouble(entity, vx);
        motionY.setDouble(entity, vy);
        motionZ.setDouble(entity, vz);
        return false;
    }

    private static boolean nativeSearch(Object teleporter, Object entity, float rotation,
                                        Search search) throws ReflectiveOperationException {
        Search previous = CURRENT.get();
        CURRENT.set(search);
        try {
            return (boolean) findExisting.invoke(teleporter, entity, rotation);
        } finally {
            if (previous == null) CURRENT.remove();
            else CURRENT.set(previous);
        }
    }

    public static void clipColumn(Args offset) {
        Search search = CURRENT.get();
        if (search != null && !search.inside(search.columnX + (int) offset.get(0),
                search.columnZ + (int) offset.get(2), COLUMN_INSET)) {
            // The native scan stops immediately below y=0.
            offset.set(1, search.belowWorld);
        }
    }

    public static boolean containsCached(Object original, long id) throws ReflectiveOperationException {
        Map<?, ?> cache = (Map<?, ?>) original;
        Long key = Long.valueOf(id);
        Search search = CURRENT.get();
        if (search == null) {
            return cache.containsKey(key);
        }
        search.cache = cache;
        search.key = key;
        Object cached = cache.get(key);
        if (cached == null) {
            return false;
        }
        if (!search.inside((int) blockX.invoke(cached), (int) blockZ.invoke(cached), COLUMN_INSET)) {
            cache.remove(key);
            return false;
        }
        return true;
    }

    public static void exit(Object actor, double x, double y, double z, float rotation,
                            float pitch, boolean player) throws ReflectiveOperationException {
        Search search = CURRENT.get();
        if (search != null && !search.inside(x, z, search.clearance)) {
            search.rejected = true;
            return;
        }
        (player ? playerExit : entityExit).invoke(actor, x, y, z, rotation, pitch);
    }

    private static double inset(double value, double lower, double upper) {
        double margin = Math.min(FALLBACK_INSET, (upper - lower) / 2.0);
        return Math.max(lower + margin, Math.min(value, upper - margin));
    }

    private static double project(double value, double lower, double upper) {
        double margin = Math.min(16.0, (upper - lower) / 2.0);
        return (int) Math.max(lower + margin, Math.min(value, upper - margin));
    }

    private static final class Origin {
        final Object entity, world;
        final Kind kind;
        final double x, y, z;

        Origin(Object entity, Object world, Kind kind, double x, double y, double z) {
            this.entity = entity;
            this.world = world;
            this.kind = kind;
            this.x = x;
            this.y = y;
            this.z = z;
        }
    }

    private static final class Search {
        final double minX, minZ, maxX, maxZ, x, y, z, clearance;
        final int columnX, columnZ, belowWorld;
        Map<?, ?> cache;
        Long key;
        boolean rejected;

        Search(Object world, Object entity) throws ReflectiveOperationException {
            Object border = worldBorder.invoke(world);
            minX = (double) NetherPortalBorder.minX.invoke(border);
            minZ = (double) NetherPortalBorder.minZ.invoke(border);
            maxX = (double) NetherPortalBorder.maxX.invoke(border);
            maxZ = (double) NetherPortalBorder.maxZ.invoke(border);
            x = entityX.getDouble(entity);
            y = entityY.getDouble(entity);
            z = entityZ.getDouble(entity);
            columnX = (int) Math.floor(x);
            columnZ = (int) Math.floor(z);
            belowWorld = -1 - (int) Math.floor(y);
            clearance = Math.max(0.5, width.getFloat(entity) / 2.0);
        }

        boolean inside(double x, double z, double inset) {
            return x >= minX + inset && x <= maxX - inset && z >= minZ + inset && z <= maxZ - inset;
        }
    }

    private NetherPortalBorder() {}
}
