package net.omkality.dj2;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import net.minecraftforge.fml.common.Loader;
import net.minecraftforge.fml.relauncher.FMLLaunchHandler;
import net.minecraftforge.fml.relauncher.Side;
import zone.rong.mixinbooter.ILateMixinLoader;

/** Required, version-pinned server adapters over installed mod behavior. */
public final class OmkalityMixinLoader implements ILateMixinLoader {
    @Override
    public List<String> getMixinConfigs() {
        return FMLLaunchHandler.side() == Side.SERVER
            ? Arrays.asList("mixins.omkalitydj2fix.wrcbe.json", "mixins.omkalitydj2fix.twilight.json",
                "mixins.omkalitydj2fix.ae2.json", "mixins.omkalitydj2fix.mekanism.json",
                "mixins.omkalitydj2fix.disconnect.json", "mixins.omkalitydj2fix.crafttweaker.json",
                "mixins.omkalitydj2fix.ftb.json", "mixins.omkalitydj2fix.divinerpg.json",
                "mixins.omkalitydj2fix.atum.json", "mixins.omkalitydj2fix.simplevoidworld.json",
                "mixins.omkalitydj2fix.extrautils2.json", "mixins.omkalitydj2fix.aether.json",
                "mixins.omkalitydj2fix.chisel.json", "mixins.omkalitydj2fix.plants.json")
            : Collections.<String>emptyList();
    }

    @Override
    public boolean shouldMixinConfigQueue(String config) {
        if ("mixins.omkalitydj2fix.plants.json".equals(config)) {
            return Loader.isModLoaded("betternether") || Loader.isModLoaded("extrautils2");
        }
        if ("mixins.omkalitydj2fix.simplevoidworld.json".equals(config)) return Loader.isModLoaded("simplevoidworld");
        if ("mixins.omkalitydj2fix.extrautils2.json".equals(config)) return Loader.isModLoaded("extrautils2");
        if ("mixins.omkalitydj2fix.aether.json".equals(config)) return Loader.isModLoaded("aether_legacy");
        return !"mixins.omkalitydj2fix.chisel.json".equals(config) || Loader.isModLoaded("chisel");
    }
}
