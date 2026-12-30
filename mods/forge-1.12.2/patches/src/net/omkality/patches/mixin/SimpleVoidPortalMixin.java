package net.omkality.patches.mixin;

import net.omkality.patches.PlatformPortals;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;
import org.spongepowered.asm.mixin.injection.Redirect;

@Mixin(targets = "me.modmuss50.svw.blocks.BlockPortal", remap = false)
public abstract class SimpleVoidPortalMixin {
    @Redirect(method = "func_180639_a", at = @At(value = "INVOKE",
        target = "Lnet/minecraft/server/management/PlayerList;transferPlayerToDimension("
            + "Lnet/minecraft/entity/player/EntityPlayerMP;ILnet/minecraft/world/Teleporter;)V"),
        require = 2, allow = 2, remap = false)
    private void omkality$transfer(@Coerce Object list, @Coerce Object player, int target,
                                    @Coerce Object teleporter) throws Exception {
        PlatformPortals.transfer(list, player, target, teleporter, false);
    }
}
