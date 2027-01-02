package net.omkality.patches;

import java.lang.reflect.Field;
import java.lang.reflect.Method;

/** Last confirmed passage for each player and portal family, stored by Forge across reconnects. */
final class PortalReturn {
    private static Class<?> player;
    private static Method data, getString, setString;
    private static NetherMovement movement;
    private static final ThreadLocal<PortalReturn> PENDING = new ThreadLocal<>();

    private final Object entity, world;
    private final int src, dst;
    private final String portal;
    private final boolean horizontal;
    private final double[] entry;

    static void install(Class<?> entity) throws ReflectiveOperationException {
        player = Class.forName("net.minecraft.entity.player.EntityPlayerMP");
        movement = new NetherMovement(player);
        data = entity.getMethod("getEntityData");
        Class<?> tag = data.getReturnType();
        getString = tag.getMethod("func_74779_i", String.class);
        setString = tag.getMethod("func_74778_a", String.class, String.class);
    }

    private PortalReturn(Object actor, Object target, int sourceId, int targetId,
                         String block, boolean flat, double[] point) {
        entity = actor;
        world = target;
        src = sourceId;
        dst = targetId;
        portal = block;
        horizontal = flat;
        entry = point;
    }

    private String key() {
        return "OmkPortal1." + portal;
    }

    private static String reference(int id, double[] pos) {
        return id + "/" + (int)(pos[0] * 2) + "/" + (int)pos[1] + "/" + (int)(pos[2] * 2);
    }

    /** Only the actual arrival frame authorizes the reverse search. Never share links by UUID or world. */
    static double[] begin(Object actor, Object target, int sourceId, int targetId, String block,
                          boolean flat, double[] entry) throws ReflectiveOperationException {
        if (!player.isInstance(actor)) return null;
        PortalReturn route = new PortalReturn(actor, target, sourceId, targetId, block, flat, entry);
        PENDING.set(route);
        String encoded = (String)getString.invoke(data.invoke(actor), route.key());
        String prefix = reference(sourceId, entry) + "/" + targetId + "/";
        if (encoded.length() > 96 || !encoded.startsWith(prefix)) return null;
        String[] parts = encoded.substring(prefix.length()).split("/", -1);
        if (parts.length != 3) return null;
        try {
            return new double[] {Integer.parseInt(parts[0]) / 2.0, Integer.parseInt(parts[1]),
                                 Integer.parseInt(parts[2]) / 2.0};
        } catch (NumberFormatException ignored) {
            return null;
        }
    }

    static void reset() {
        PENDING.remove();
    }

    /** Record a link only when a native transfer finished beside an active destination frame. */
    static void finish(Object actor, Object target, double x, double y, double z)
            throws ReflectiveOperationException {
        PortalReturn route = PENDING.get();
        reset();
        if (route == null || route.entity != actor || route.world != target) return;
        double[] end = PortalFrame.nearest(target, route.portal, x, y, z, route.horizontal);
        if (end != null) {
            movement.arrived(actor, route.portal);
            setString.invoke(data.invoke(actor), route.key(),
                reference(route.dst, end) + "/" + reference(route.src, route.entry));
        }
    }

    /**
     * A Nether transfer can happen inside the player update. The enclosing network tick
     * then restores its pre-update coordinates in the new world, where WorldBorder can
     * move the player again before the client acknowledges the actual destination.
     */
    static final class NetherMovement {
        private final Field connection, owner;
        private final Method capture;

        NetherMovement(Class<?> playerType) throws ReflectiveOperationException {
            connection = playerType.getField("field_71135_a");
            Class<?> handler = connection.getType();
            owner = handler.getField("field_147369_b");
            capture = handler.getDeclaredMethod("func_184342_d");
            capture.setAccessible(true);
        }

        /** Recapture both movement baselines without changing the pending teleport or its ID. */
        void arrived(Object actor, String portal) throws ReflectiveOperationException {
            if (!"minecraft:portal".equals(portal)) return;
            Object handler = connection.get(actor);
            if (handler != null && owner.get(handler) == actor) capture.invoke(handler);
        }
    }
}
