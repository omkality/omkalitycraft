package net.omkality.client.bootstrap;

import java.util.Collections;
import java.util.List;
import net.minecraftforge.fml.common.Loader;
import net.minecraftforge.fml.relauncher.FMLLaunchHandler;
import net.minecraftforge.fml.relauncher.Side;
import zone.rong.mixinbooter.ILateMixinLoader;

/** Install navigation only for the two reviewed quest screens in the DJ2 client. */
public final class QuestNavigationLoader implements ILateMixinLoader {
    @Override public List<String> getMixinConfigs() {
        return FMLLaunchHandler.side() == Side.CLIENT && OmkalityClientLoader.isDj2()
                && Loader.isModLoaded("betterquesting") && Loader.isModLoaded("bqtweaker")
            ? Collections.singletonList("mixins.omkalityclient.quests.json")
            : Collections.<String>emptyList();
    }
}
