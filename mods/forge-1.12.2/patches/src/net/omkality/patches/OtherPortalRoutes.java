package net.omkality.patches;

import java.lang.reflect.Field;
import net.minecraftforge.fml.common.Loader;

/** DJ2 native portal searches that start at the transferred entity's X/Z. */
final class OtherPortalRoutes {
    private static final String TWILIGHT_PORTAL = "twilightforest:twilight_portal";
    private static Class<?> twilight, lightning, erebus, abyssal, arcana, vethea;
    private static Field abyssalPortal;

    static void install() throws Exception {
        arcana = verified("divinerpg", "divinerpg.utils.portals.description.ArcanaTeleporter", "divinerpg.1.7.1");
        vethea = verified("divinerpg", "divinerpg.utils.portals.VetheaPortal", "divinerpg.1.7.1");
        twilight = verified("twilightforest", "twilightforest.TFTeleporter", "twilightforest.3.15.1");
        lightning = verified("lightningcraft", "sblectric.lightningcraft.dimensions.TeleporterLC",
            "lightningcraft.2.9.7_1");
        erebus = verified("erebus", "erebus.world.teleporter.TeleporterErebus", "erebus.1.0.32");
        abyssal = verified("abyssalcraft", "com.shinoow.abyssalcraft.common.world.TeleporterAC",
            "abyssalcraft.1.10.4");
        if (abyssal != null) {
            abyssalPortal = abyssal.getDeclaredField("portal");
            abyssalPortal.setAccessible(true);
        }
    }

    private static Class<?> verified(String mod, String type, String key) throws Exception {
        if (!Loader.isModLoaded(mod)) return null;
        VerifiedArtifacts.requireClass(type, key);
        return Class.forName(type);
    }

    /** The caller must also confirm contact with the returned portal in the source world. */
    static String portal(Object teleporter, int src, int dst) throws ReflectiveOperationException {
        if (teleporter == null) return null;
        Class<?> type = teleporter.getClass();
        if (type == arcana && pair(src, dst, 0, 426)) return "divinerpg:arcana_portal";
        if (type == vethea && src == 0 && dst == 427) return "divinerpg:vethea_portal";
        if (type == twilight && pair(src, dst, 0, 7)) return TWILIGHT_PORTAL;
        if (type == lightning && pair(src, dst, 0, -9)) return "lightningcraft:under_portal";
        if (type == erebus && pair(src, dst, 0, 66)) return "erebus:portal";
        if (type == abyssal) {
            // TeleporterAC serves several gates. Exclude spells, shortcuts and the Dark Realm.
            String expected;
            if (pair(src, dst, 0, 50)) expected = "abyssalcraft:abyportal";
            else if (pair(src, dst, 50, 51)) expected = "abyssalcraft:dreadportal";
            else if (pair(src, dst, 51, 52)) expected = "abyssalcraft:omotholportal";
            else return null;
            Object block = abyssalPortal.get(teleporter);
            if (block != null && expected.equals(PortalFrame.registryName(block))) return expected;
        }
        return null;
    }

    static boolean horizontal(String portal) {
        return TWILIGHT_PORTAL.equals(portal) || "divinerpg:arcana_portal".equals(portal);
    }

    private static boolean pair(int src, int dst, int a, int b) {
        return (src == a && dst == b) || (src == b && dst == a);
    }

    private OtherPortalRoutes() {}
}
