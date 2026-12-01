package net.omkality.patches.mixin;

import java.util.Random;
import net.minecraft.util.math.BlockPos;
import net.minecraft.world.World;
import net.omkality.patches.VanillaBoundaryGuard;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;
import org.spongepowered.asm.mixin.injection.callback.LocalCapture;

@Mixin(targets = {
    "net.minecraft.entity.monster.EntityEnderman$AITakeBlock",
    "net.minecraft.entity.monster.EntityEnderman$AIPlaceBlock"
}, remap = false)
public abstract class EndermanSpawnMixin {
    // Both 1.12.2 tasks choose the target before reading or changing the block.
    @Inject(method = "func_75246_d()V", at = @At(value = "INVOKE", ordinal = 0,
        target = "Lnet/minecraft/world/World;func_180495_p(Lnet/minecraft/util/math/BlockPos;)Lnet/minecraft/block/state/IBlockState;"),
        locals = LocalCapture.CAPTURE_FAILHARD, cancellable = true, require = 1, remap = false)
    private void omkality$keepSpawnBlock(CallbackInfo callback, Random random, World world,
            int x, int y, int z, BlockPos target) {
        if (VanillaBoundaryGuard.isProtectedSpawn(world, target)) callback.cancel();
    }
}
