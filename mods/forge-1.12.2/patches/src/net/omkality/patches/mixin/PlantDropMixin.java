package net.omkality.patches.mixin;

import net.minecraft.entity.item.EntityItem;
import net.omkality.patches.PlantDrops;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Pseudo;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/** Only the three reviewed plants. Vanilla cactus and other damage sources stay untouched. */
@Pseudo
@Mixin(targets = {PlantDrops.NETHER_CACTUS, PlantDrops.BARREL_CACTUS, PlantDrops.ENDER_LILY}, remap = false)
public abstract class PlantDropMixin {
    @Inject(method = "func_180634_a(Lnet/minecraft/world/World;Lnet/minecraft/util/math/BlockPos;"
            + "Lnet/minecraft/block/state/IBlockState;Lnet/minecraft/entity/Entity;)V",
        at = @At(value = "INVOKE", target = "Lnet/minecraft/entity/Entity;func_70097_a("
            + "Lnet/minecraft/util/DamageSource;F)Z"),
        cancellable = true, require = 1, allow = 1, remap = false)
    private void omkality$keepDroppedItems(@Coerce Object world, @Coerce Object pos,
                                           @Coerce Object state, @Coerce Object entity, CallbackInfo callback) {
        if (entity instanceof EntityItem) callback.cancel();
    }
}
