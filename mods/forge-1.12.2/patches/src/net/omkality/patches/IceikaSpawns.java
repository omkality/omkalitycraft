package net.omkality.patches;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** DJ2 natural monster ceilings, applied before vanilla chunk scaling. */
public final class IceikaSpawns {
    private static final int ICEIKA = 425;
    private static final String ICEIKA_PROVIDER = "divinerpg.dimensions.iceika.WorldProviderIceika";
    private static final int LIMIT = configuredLimit(System.getenv("OMK_DJ2_ICEIKA_MONSTER_CAP"));
    private static final Map<Integer, Integer> CAPS = caps();

    private IceikaSpawns() {}

    static int configuredLimit(String setting) {
        if (setting == null || setting.isEmpty()) return 130;
        if (!setting.matches("70|105|130|140|170|210")) {
            throw new IllegalArgumentException("OMK_DJ2_ICEIKA_MONSTER_CAP must be 70, 105, 130, 140, 170 or 210");
        }
        return Integer.parseInt(setting);
    }

    /** Resolve the configured ceiling during initialization. */
    public static int limit() { return LIMIT; }

    private static Map<Integer, Integer> caps() {
        Map<Integer, Integer> caps = new LinkedHashMap<>();
        caps.put(0, 140);       // Overworld
        caps.put(-1, 170);      // Nether
        caps.put(1, 120);       // End
        caps.put(-18000, 140);  // Resource world
        caps.put(17, 170);      // Atum
        caps.put(4, 170);       // Aether
        caps.put(7, 120);       // Twilight Forest
        caps.put(66, 170);      // Erebus
        caps.put(-9, 140);      // Underworld
        caps.put(-11325, 105);  // Deep Dark
        caps.put(14676, 105);   // Emptiness
        caps.put(-100, 70);     // Simple Void World
        caps.put(ICEIKA, LIMIT);
        caps.put(420, 150);     // Eden
        caps.put(421, 150);     // Wildwood
        caps.put(422, 130);     // Apalachia
        caps.put(423, 130);     // Skythern
        caps.put(424, 150);     // Mortum
        caps.put(426, 150);     // Arcana
        caps.put(427, 130);     // Vethea
        caps.put(50, 140);      // Abyssal Wasteland
        caps.put(51, 170);      // Dreadlands
        caps.put(52, 140);      // Omothol
        caps.put(53, 105);      // Dark Realm
        caps.put(-28, 105);     // Moon
        caps.put(-29, 105);     // Mars
        caps.put(-30, 70);      // Asteroids
        caps.put(-31, 105);     // Venus
        return Collections.unmodifiableMap(caps);
    }

    /** Ordered dimension ID to configured ceiling mapping for the server startup log. */
    public static String table() { return CAPS.toString(); }

    static int ceiling(int dimension, String provider, int original) {
        if (dimension == ICEIKA && !ICEIKA_PROVIDER.equals(provider)) return original;
        Integer cap = CAPS.get(dimension);
        return cap == null ? original : Math.min(original, cap);
    }

    // Forge adds getDimension() to WorldProvider. Cache the inherited field and
    // method once per world class, never the dimension of a particular instance.
    private static final class Access {
        final Field provider;
        final Method dimension;

        Access(Class<?> world) throws ReflectiveOperationException {
            provider = world.getField("field_73011_w");
            dimension = provider.getType().getMethod("getDimension");
        }
    }

    private static final ClassValue<Access> ACCESS = new ClassValue<Access>() {
        @Override protected Access computeValue(Class<?> world) {
            try {
                return new Access(world);
            } catch (ReflectiveOperationException error) {
                throw new IllegalStateException("Cannot resolve world dimension", error);
            }
        }
    };

    /** Leave other categories and dynamic or technical dimensions to the pack. */
    public static int cap(Object world, Object category, int original) {
        if (!(category instanceof Enum<?>) || !"MONSTER".equals(((Enum<?>) category).name())) return original;
        Access access = ACCESS.get(world.getClass());
        try {
            Object provider = access.provider.get(world);
            if (provider == null) return original;
            int dimension = (int) access.dimension.invoke(provider);
            return ceiling(dimension, provider.getClass().getName(), original);
        } catch (ReflectiveOperationException error) {
            throw new IllegalStateException("Cannot read world dimension", error);
        }
    }
}
