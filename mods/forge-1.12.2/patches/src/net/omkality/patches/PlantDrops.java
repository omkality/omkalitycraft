package net.omkality.patches;

import net.minecraftforge.fml.common.Loader;

/** Bind the optional plant mixin targets to the reviewed DJ2 implementations. */
public final class PlantDrops {
    public static final String NETHER_CACTUS = "paulevs.betternether.blocks.BlockNetherCactus";
    public static final String BARREL_CACTUS = "paulevs.betternether.blocks.BlockBarrelCactus";
    public static final String ENDER_LILY = "com.rwtema.extrautils2.blocks.BlockEnderLilly";

    private PlantDrops() {}
    /** Refuse an unreviewed plant implementation on the dedicated server. */
    public static void verify() throws Exception {
        if (Loader.isModLoaded("betternether")) {
            VerifiedArtifacts.requireClass(NETHER_CACTUS, "betternether.0.1.8.6");
            VerifiedArtifacts.requireClass(BARREL_CACTUS, "betternether.0.1.8.6");
        }
        if (Loader.isModLoaded("extrautils2")) {
            VerifiedArtifacts.requireClass(ENDER_LILY, "extrautils2.1.9.9");
        }
    }
}
