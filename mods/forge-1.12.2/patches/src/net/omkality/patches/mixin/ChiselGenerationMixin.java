package net.omkality.patches.mixin;

import net.omkality.patches.PolishedAndesite;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.ModifyArgs;
import org.spongepowered.asm.mixin.injection.invoke.arg.Args;

@Mixin(targets = "team.chisel.common.util.GenerationHandler", remap = false)
public abstract class ChiselGenerationMixin {
    @ModifyArgs(method = "addGeneration(Lnet/minecraft/block/state/IBlockState;"
        + "Lteam/chisel/common/util/GenerationHandler$WorldGenInfo;)V",
        at = @At(value = "INVOKE", target = "Lnet/minecraft/world/gen/feature/WorldGenMinable;<init>("
            + "Lnet/minecraft/block/state/IBlockState;ILcom/google/common/base/Predicate;)V"),
        require = 1, allow = 1, remap = false)
    private void omkality$preserveAndesite(Args arguments) throws ReflectiveOperationException {
        arguments.set(2, PolishedAndesite.protect(arguments.get(2)));
    }
}
