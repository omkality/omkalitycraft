package net.omkality.patches;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Map;
import net.minecraftforge.fml.common.Loader;
import org.spongepowered.asm.mixin.injection.invoke.arg.Args;

/** Retain native portal pairing while restricting exits to the destination border. */
public final class NetherPortalBorder {
    // A new portal can be built 16 blocks from the search center. The larger
    // inset also keeps the subsequent native search and a full frame inside.
    private static final double FALLBACK_INSET = 128 + 21 + 3;
    private static final double COLUMN_INSET = 3;
    private static final ThreadLocal<Search> CURRENT = new ThreadLocal<>();

    private static Field destination, provider, iceikaPortal;
    private static Field entityX, entityY, entityZ, width, yaw, motionX, motionY, motionZ;
    private static Method dimension, worldBorder, minX, minZ, maxX, maxZ;
    private static Method findExisting, setPosition, entityExit, playerExit;
    private static Method blockName, blockX, blockZ;

    public static void install() throws Exception {
        Class<?> teleporter = Class.forName("net.minecraft.world.Teleporter");
        Class<?> world = Class.forName("net.minecraft.world.World");
        Class<?> border = Class.forName("net.minecraft.world.border.WorldBorder");
        Class<?> entity = Class.forName("net.minecraft.entity.Entity");
        Class<?> network = Class.forName("net.minecraft.network.NetHandlerPlayServer");
        Class<?> blockPos = Class.forName("net.minecraft.util.math.BlockPos");
        destination = field(teleporter, "field_85192_a");
        provider = world.getField("field_73011_w");
        dimension = provider.getType().getMethod("getDimension");
        worldBorder = world.getMethod("func_175723_af");
        minX = border.getMethod("func_177726_b");
        minZ = border.getMethod("func_177736_c");
        maxX = border.getMethod("func_177728_d");
        maxZ = border.getMethod("func_177733_e");
        entityX = entity.getField("field_70165_t");
        entityY = entity.getField("field_70163_u");
        entityZ = entity.getField("field_70161_v");
        width = entity.getField("field_70130_N");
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
            iceikaPortal = field(Class.forName(type), "portal");
            blockName = iceikaPortal.getType().getMethod("getRegistryName");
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
                               boolean divine) throws ReflectiveOperationException {
        Object world = destination.get(teleporter);
        int id = (int) dimension.invoke(provider.get(world));
        boolean guarded = divine
            ? iceikaPortal != null && "divinerpg:iceika_portal".equals(
                String.valueOf(blockName.invoke(iceikaPortal.get(teleporter))))
            : id == 0 || id == -1;
        if (!guarded) {
            return nativeSearch(teleporter, entity, rotation, null);
        }
        Search search = new Search(world, entity);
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
        search.cache.remove(search.key);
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
