package net.omkality.patches;

import java.lang.reflect.Method;

/** Last confirmed passage for each player and portal family, stored by Forge across reconnects. */
final class PortalReturn {
    private static Class<?> player;
    private static Method data, getString, setString;
    private static final ThreadLocal<PortalReturn> PENDING = new ThreadLocal<>();

    private final Object entity, world;
    private final int src, dst;
    private final String portal;
    private final boolean horizontal;
    private final double[] entry;

    static void install(Class<?> entity) throws ReflectiveOperationException {
        player = Class.forName("net.minecraft.entity.player.EntityPlayerMP");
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
            setString.invoke(data.invoke(actor), route.key(),
                reference(route.dst, end) + "/" + reference(route.src, route.entry));
        }
    }
}
