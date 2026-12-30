package net.omkality.patches.mixin;

import net.omkality.patches.PlatformPortals;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;
import org.spongepowered.asm.mixin.injection.Redirect;

@Mixin(targets = "com.rwtema.extrautils2.blocks.BlockTeleporter$EventHandler", remap = false)
public abstract class DeepDarkPortalMixin {
    @Redirect(method = "processMap", at = @At(value = "INVOKE",
        target = "Lnet/minecraft/server/management/PlayerList;transferPlayerToDimension("
            + "Lnet/minecraft/entity/player/EntityPlayerMP;ILnet/minecraft/world/Teleporter;)V"),
        require = 1, allow = 1, remap = false)
    private static void omkality$transfer(@Coerce Object list, @Coerce Object player, int target,
                                    @Coerce Object teleporter) throws Exception {
        PlatformPortals.transfer(list, player, target, teleporter, true);
    }
}
