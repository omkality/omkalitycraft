package net.omkality.patches.mixin;

import net.omkality.patches.MachineRecipes;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.ModifyArgs;
import org.spongepowered.asm.mixin.injection.invoke.arg.Args;

/** Restrict only JEI transfers, leaving network extraction, import buses and other fuzzy filters alone. */
@Mixin(targets = MachineRecipes.TRANSFER, remap = false)
public abstract class MachineTransferMixin implements MachineRecipes.Installed {
    private static final String HANDLER = "Lappeng/util/inv/AdaptorItemHandler;";
    private static final String PARAMETERS = "(ILnet/minecraft/item/ItemStack;Lappeng/api/config/FuzzyMode;"
        + "Lappeng/util/inv/IInventoryDestination;)Lnet/minecraft/item/ItemStack;";

    @ModifyArgs(method = "serverPacketData",
        at = @At(value = "INVOKE", target = HANDLER + "removeSimilarItems" + PARAMETERS),
        require = 1, allow = 1, remap = false)
    private void omkality$transferMachine(Args args) {
        args.set(3, MachineRecipes.filter(args.get(1), args.get(3)));
    }

    @ModifyArgs(method = "serverPacketData",
        at = @At(value = "INVOKE", target = HANDLER + "simulateSimilarRemove" + PARAMETERS),
        require = 1, allow = 1, remap = false)
    private void omkality$previewMachine(Args args) {
        args.set(3, MachineRecipes.filter(args.get(1), args.get(3)));
    }
}
