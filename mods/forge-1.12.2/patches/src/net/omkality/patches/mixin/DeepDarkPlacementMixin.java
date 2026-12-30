package net.omkality.patches.mixin;

import net.omkality.patches.PlatformPortals;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(targets = "com.rwtema.extrautils2.dimensions.TeleporterBase", remap = false)
public abstract class DeepDarkPlacementMixin {
    @Inject(method = "func_180266_a", at = @At("HEAD"), cancellable = true,
        require = 1, allow = 1, remap = false)
    private void omkality$land(@Coerce Object player, float yaw, CallbackInfo callback) throws Exception {
        if (PlatformPortals.land(this, player)) callback.cancel();
    }
}
