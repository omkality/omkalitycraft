package net.omkality.client.mixin.chisel;

import com.llamalad7.mixinextras.injector.wrapoperation.Operation;
import com.llamalad7.mixinextras.injector.wrapoperation.WrapOperation;
import net.minecraft.block.Block;
import net.minecraft.block.state.IBlockState;
import net.minecraft.client.particle.ParticleManager;
import net.minecraft.util.ResourceLocation;
import net.minecraft.util.math.BlockPos;
import net.minecraft.world.World;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;

/** Keep the broken Chisel variant when the block update arrives before event 2001. */
@Mixin(value = ParticleManager.class, remap = false)
public abstract class ChiselBreakParticlesMixin {
    @WrapOperation(method = "func_180533_a(Lnet/minecraft/util/math/BlockPos;Lnet/minecraft/block/state/IBlockState;)V",
        at = @At(value = "INVOKE", target = "Lnet/minecraft/block/Block;addDestroyEffects(Lnet/minecraft/world/World;"
            + "Lnet/minecraft/util/math/BlockPos;Lnet/minecraft/client/particle/ParticleManager;)Z"),
        require = 1, allow = 1, remap = false)
    private boolean omkality$keepBrokenVariant(Block block, World world, BlockPos pos, ParticleManager particles,
            Operation<Boolean> original, BlockPos eventPos, IBlockState broken) {
        ResourceLocation id = block.getRegistryName();
        if (id != null && id.toString().startsWith("chisel:") && world.func_180495_p(eventPos) != broken) {
            // Chisel reads the replacement (often air). Returning false lets Forge
            // emit its usual fragments from the original state carried by the event.
            return false;
        }
        return original.call(block, world, pos, particles);
    }
}
