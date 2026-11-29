package net.omkality.patches.mixin;

import net.omkality.patches.NetherPortalBorder;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfoReturnable;

@Mixin(targets = "me.modmuss50.svw.blocks.BlockPortal", remap = false)
public abstract class SimpleVoidPortalMixin {
    @Inject(method = "func_180639_a", at = @At(value = "INVOKE", ordinal = 0,
        target = "Lnet/minecraft/server/management/PlayerList;transferPlayerToDimension("
            + "Lnet/minecraft/entity/player/EntityPlayerMP;ILnet/minecraft/world/Teleporter;)V"),
        cancellable = true, require = 1, allow = 1, remap = false)
    private void omkality$checkDestination(@Coerce Object world, @Coerce Object pos, @Coerce Object state,
                                           @Coerce Object player, @Coerce Object hand, @Coerce Object side,
                                           float hitX, float hitY, float hitZ, CallbackInfoReturnable<Boolean> callback)
            throws ReflectiveOperationException {
        if (NetherPortalBorder.rejectSimpleVoidExit(world, pos, player)) {
            callback.setReturnValue(true);
        }
    }
}
