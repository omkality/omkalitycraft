package appeng.util.inv;

import net.minecraft.item.ItemStack;

/** Compile-only AE2 inventory filter evaluated before item extraction. */
public interface IInventoryDestination {
    boolean canInsert(ItemStack candidate);
}
