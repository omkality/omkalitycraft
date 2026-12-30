package net.omkality.patches.mixin;

import java.util.Random;
import net.omkality.patches.PlatformPortals;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(targets = "com.rwtema.extrautils2.blocks.BlockTeleporter", remap = false)
public abstract class DeepDarkTorchMixin {
    @Inject(method = "func_180650_b", at = @At("HEAD"), cancellable = true,
        require = 1, allow = 1, remap = false)
    private void omkality$guardScheduledTorch(@Coerce Object world, @Coerce Object pos,
                                              @Coerce Object state, Random random, CallbackInfo callback)
            throws Exception {
        if (!PlatformPortals.allowTorch(world, pos, state)) callback.cancel();
    }
}
