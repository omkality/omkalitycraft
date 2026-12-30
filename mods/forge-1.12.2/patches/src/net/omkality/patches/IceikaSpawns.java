package net.omkality.patches;

import java.lang.reflect.Field;
import net.minecraft.world.World;

/** Per-world ceiling on the natural monster budget, before vanilla chunk scaling. */
public final class IceikaSpawns {
    private static final String PROVIDER = "divinerpg.dimensions.iceika.WorldProviderIceika";
    private static final Field WORLD_PROVIDER;
    private static final int LIMIT = configuredLimit(System.getenv("OMK_DJ2_ICEIKA_MONSTER_CAP"));

    static {
        try {
            WORLD_PROVIDER = World.class.getField("field_73011_w");
        } catch (NoSuchFieldException error) {
            throw new ExceptionInInitializerError(error);
        }
    }

    private IceikaSpawns() {}

    private static int configuredLimit(String setting) {
        if (setting == null || setting.isEmpty()) return 130;
        if (!setting.matches("70|105|130|140|170|210")) {
            throw new IllegalArgumentException("OMK_DJ2_ICEIKA_MONSTER_CAP must be 70, 105, 130, 140, 170 or 210");
        }
        return Integer.parseInt(setting);
    }

    /** Resolve the configured ceiling during initialization. */
    public static int limit() { return LIMIT; }

    /** Return the original value for every other provider, category or lower cap. */
    public static int cap(Object world, Object category, int original) {
        if (original <= LIMIT || !"MONSTER".equals(((Enum<?>) category).name())) return original;
        try {
            Object provider = WORLD_PROVIDER.get(world);
            return provider != null && PROVIDER.equals(provider.getClass().getName()) ? LIMIT : original;
        } catch (IllegalAccessException error) {
            throw new IllegalStateException("Cannot read world provider", error);
        }
    }
}
