package net.omkality.patches.mixin;

import crafttweaker.api.item.IIngredient;
import crafttweaker.api.item.IItemStack;
import net.omkality.patches.MachineRecipes;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Redirect;

/** Use the same guarded match for crafting checks, results and remaining items. */
@Mixin(targets = MachineRecipes.SHAPED, remap = false)
public abstract class MachineIngredientMixin implements MachineRecipes.Installed {
    @Redirect(method = "checkRecipe([[Lcrafttweaker/api/item/IIngredient;Lnet/minecraft/inventory/InventoryCrafting;)"
            + "Lstanhebben/zenscript/util/Pair;",
        at = @At(value = "INVOKE", target = "Lcrafttweaker/api/item/IIngredient;matches("
            + "Lcrafttweaker/api/item/IItemStack;)Z"), require = 1, allow = 1, remap = false)
    private boolean omkality$matchMachine(IIngredient ingredient, IItemStack candidate) {
        return MachineRecipes.matches(ingredient, candidate);
    }
}
