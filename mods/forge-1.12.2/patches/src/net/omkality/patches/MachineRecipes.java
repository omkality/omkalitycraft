package net.omkality.patches;

import appeng.util.inv.IInventoryDestination;
import com.rwtema.extrautils2.machine.ItemBlockMachine;
import crafttweaker.api.item.IIngredient;
import crafttweaker.api.item.IItemStack;
import java.util.Objects;
import net.minecraft.item.ItemStack;
import net.minecraft.nbt.NBTTagCompound;

/** Preserve Extra Utilities 2 machine identity at the two points which can ignore its Type. */
public final class MachineRecipes {
    public static final String SHAPED = "crafttweaker.mc1120.recipes.MCRecipeShaped";
    public static final String TRANSFER = "appeng.core.sync.packets.PacketJEIRecipe";

    private MachineRecipes() {}

    /** Marker for the two version-specific server hooks. */
    public interface Installed {}

    /** Check the loaded implementations and their mixins before enabling the server. */
    public static void verify() throws Exception {
        VerifiedArtifacts.requireClass(ItemBlockMachine.class.getName(), "extrautils2.1.9.9");
        VerifiedArtifacts.requireClass(SHAPED, "crafttweaker.4.1.20.711");
        VerifiedArtifacts.requireClass(TRANSFER, "ae2.planes.0.56.4");
        if (!Installed.class.isAssignableFrom(Class.forName(SHAPED))
                || !Installed.class.isAssignableFrom(Class.forName(TRANSFER))) {
            throw new IllegalStateException("Missing DJ2 machine recipe adapter");
        }
    }

    /** Keep native ingredient conditions, including ore dictionary and explicitly typed upgrades. */
    public static boolean matches(IIngredient ingredient, IItemStack candidate) {
        if (!ingredient.matches(candidate)) return false;
        if (!(ingredient instanceof IItemStack)) return true;
        Object required = ((IItemStack) ingredient).getInternal();
        if (!(required instanceof ItemStack) || !isMachine((ItemStack) required)) return true;
        Object actual = candidate.getInternal();
        return actual instanceof ItemStack && compatible((ItemStack) required, (ItemStack) actual);
    }

    /** Narrow only JEI's fuzzy inventory fallback, letting AE2 continue searching later slots. */
    public static IInventoryDestination filter(ItemStack requested, IInventoryDestination previous) {
        if (!isMachine(requested)) return previous;
        return candidate -> compatible(requested, candidate) && (previous == null || previous.canInsert(candidate));
    }

    private static boolean isMachine(ItemStack stack) {
        return stack != null && stack.func_77973_b() instanceof ItemBlockMachine;
    }

    private static boolean compatible(ItemStack requested, ItemStack candidate) {
        return isMachine(candidate) && Objects.equals(type(requested), type(candidate));
    }

    private static String type(ItemStack stack) {
        NBTTagCompound tag = stack.func_77978_p();
        return tag != null && tag.func_74764_b("Type") ? tag.func_74779_i("Type") : null;
    }
}
