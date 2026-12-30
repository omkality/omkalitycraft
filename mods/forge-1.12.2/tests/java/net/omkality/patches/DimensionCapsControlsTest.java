package net.omkality.patches;

/** Exercise the Forge field/method boundary without loading Minecraft. */
public final class DimensionCapsControlsTest {
    private enum Type { MONSTER, CREATURE, AMBIENT, WATER_CREATURE }

    public static class Provider {
        int dimension;
        public int getDimension() { return dimension; }
    }

    public static class World {
        public Provider field_73011_w = new Provider();
    }

    public static final class WorldServer extends World {}

    private static void require(boolean passed, String reason) {
        if (!passed) throw new AssertionError(reason);
    }

    private static void checkWorlds(World world, int expected, int... dimensions) {
        for (int id : dimensions) {
            world.field_73011_w.dimension = id;
            for (int original : new int[] {0, 60, expected - 1, expected, 170, 210}) {
                for (Type type : Type.values()) {
                    int want = type == Type.MONSTER ? Math.min(original, expected) : original;
                    int actual = IceikaSpawns.cap(world, type, original);
                    require(actual == want, "dimension " + id + ", " + type + ", original " + original);
                }
            }
        }
    }

    private static void checkIceika() {
        require(IceikaSpawns.configuredLimit(null) == 130, "unset Iceika default");
        require(IceikaSpawns.configuredLimit("") == 130, "empty Iceika default");
        for (int value : new int[] {70, 105, 130, 140, 170, 210}) {
            require(IceikaSpawns.configuredLimit(String.valueOf(value)) == value, "legacy limit " + value);
        }
        for (String invalid : new String[] {"0", "120", "150", " 130", "130 ", "-1", "abc", "211"}) {
            try {
                IceikaSpawns.configuredLimit(invalid);
                throw new AssertionError("accepted invalid Iceika setting " + invalid);
            } catch (IllegalArgumentException expected) {
                require(expected.getMessage().contains("OMK_DJ2_ICEIKA_MONSTER_CAP"), "setting diagnostic");
            }
        }
        String setting = System.getenv("OMK_DJ2_ICEIKA_MONSTER_CAP");
        int limit = setting == null || setting.isEmpty() ? 130 : Integer.parseInt(setting);
        require(IceikaSpawns.limit() == limit, "legacy limit accessor");
        String provider = "divinerpg.dimensions.iceika.WorldProviderIceika";
        for (int original : new int[] {0, 60, 105, 130, 170, 210, 250}) {
            require(IceikaSpawns.ceiling(425, provider, original) == Math.min(original, limit),
                    "Iceika budget " + original);
        }
        require(IceikaSpawns.ceiling(425, provider + "Other", 210) == 210, "Iceika exact provider");
        require(IceikaSpawns.ceiling(999, provider, 210) == 210, "Iceika pinned ID");
    }

    public static void main(String[] args) {
        checkIceika();
        World world = new WorldServer();
        checkWorlds(world, 70, -100, -30);
        checkWorlds(world, 105, -11325, 14676, 53, -28, -29, -31);
        checkWorlds(world, 120, 1, 7);
        checkWorlds(world, 130, 422, 423, 427);
        checkWorlds(world, 140, 0, -18000, -9, 50, 52);
        checkWorlds(world, 150, 420, 421, 424, 426);
        checkWorlds(world, 170, -1, 17, 4, 66, 51);
        // Technical, dynamic and unknown IDs, plus a non-Iceika provider using 425.
        checkWorlds(world, Integer.MAX_VALUE, 2, -9999, 999, 425, Integer.MIN_VALUE);
        world.field_73011_w = null;
        require(IceikaSpawns.cap(world, Type.MONSTER, 210) == 210, "absent provider");
        require(IceikaSpawns.cap(new Object(), Type.CREATURE, 210) == 210, "ignore other categories");
        require(IceikaSpawns.cap(new Object(), "MONSTER", 210) == 210, "ignore non-enum category");
        String table = "{0=140, -1=170, 1=120, -18000=140, 17=170, 4=170, 7=120, 66=170, -9=140, "
            + "-11325=105, 14676=105, -100=70, 425=" + IceikaSpawns.limit()
            + ", 420=150, 421=150, 422=130, 423=130, 424=150, 426=150, 427=130, "
            + "50=140, 51=170, 52=140, 53=105, -28=105, -29=105, -30=70, -31=105}";
        require(IceikaSpawns.table().equals(table), "startup table");
        System.out.println("DJ2 dimension monster cap controls passed " + table);
    }
}
