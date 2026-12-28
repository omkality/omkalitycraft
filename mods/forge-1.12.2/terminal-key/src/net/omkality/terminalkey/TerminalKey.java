package net.omkality.terminalkey;

import net.minecraft.creativetab.CreativeTabs;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.item.Item;
import net.minecraft.item.ItemStack;
import net.minecraft.util.math.BlockPos;
import net.minecraft.world.IBlockAccess;
import net.minecraftforge.event.RegistryEvent;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.common.event.FMLPreInitializationEvent;
import net.minecraftforge.fml.common.event.FMLServerStoppedEvent;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;

/** Reusable terminal key for a separate, matched DJ2 development client and server. */
@Mod(modid=TerminalKey.ID, name="Omkality Terminal Key", version="0.1.0-dev",
     acceptedMinecraftVersions="[1.12.2]", acceptableRemoteVersions="[0.1.0-dev]",
     dependencies="required-after:appliedenergistics2;required-after:ftblib;required-after:ftbutilities;required-after:mixinbooter")
@Mod.EventBusSubscriber(modid=TerminalKey.ID)
public final class TerminalKey {
    public static final String ID = "omkterminalkey";
    public static final Item KEY = new KeyItem();

    /** Register the item on both sides. */
    @SubscribeEvent
    public static void register(RegistryEvent.Register<Item> event) {
        event.getRegistry().register(KEY);
    }

    /** The one channel carries only server-authored labels. */
    @Mod.EventHandler
    public void prepare(FMLPreInitializationEvent event) {
        Labels.init();
    }

    /** Discard transient references on integrated-server restart. */
    @Mod.EventHandler
    public void stopped(FMLServerStoppedEvent event) {
        Labels.reset();
    }

    private static final class KeyItem extends Item {
        KeyItem() {
            setRegistryName(ID, "terminal_key");
            func_77655_b(ID + ".terminal_key");
            func_77625_d(1);
            func_77637_a(CreativeTabs.field_78040_i);
        }

        // Forge adds this virtual method to Item. Allow shift-use on a cable bus
        // only, without turning this key into a general-purpose sneak override.
        @SuppressWarnings("unused")
        public boolean doesSneakBypassUse(ItemStack stack, IBlockAccess world,
                                           BlockPos pos, EntityPlayer player) {
            return world.func_175625_s(pos) instanceof appeng.api.parts.IPartHost;
        }
    }
}
