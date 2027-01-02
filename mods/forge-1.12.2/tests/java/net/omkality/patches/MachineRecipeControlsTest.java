package net.omkality.patches;

import appeng.util.inv.IInventoryDestination;
import com.rwtema.extrautils2.machine.ItemBlockMachine;
import crafttweaker.api.item.IItemStack;
import net.minecraft.item.Item;
import net.minecraft.item.ItemStack;
import net.minecraft.nbt.NBTTagCompound;

/** Exercise the two pre-consumption predicates with the compile-only ABI. */
public final class MachineRecipeControlsTest {
    private static final Item MACHINE = new ItemBlockMachine() {};
    private static final Item OTHER = new Item() {};

    private static final class Stack extends ItemStack implements IItemStack {
        private final Item item;
        private final NBTTagCompound tag;

        Stack(Item item, String type, String name) {
            this.item = item;
            tag = type == null && name == null ? null : new NBTTagCompound() {
                public boolean func_74764_b(String key) {
                    return "Type".equals(key) ? type != null : "Name".equals(key) && name != null;
                }
                public String func_74779_i(String key) {
                    return "Type".equals(key) ? type : name;
                }
            };
        }

        public Item func_77973_b() { return item; }
        public NBTTagCompound func_77978_p() { return tag; }
        public Object getInternal() { return this; }
        public boolean matches(IItemStack other) { return item == ((Stack) other).item; }
    }

    private static void expect(boolean actual, boolean expected) {
        if (actual != expected) throw new AssertionError("Unexpected ingredient decision: " + actual);
    }

    /** Exercise both directions, named stacks, non-machine ingredients and existing AE2 restrictions. */
    public static void main(String[] args) {
        Stack blank = new Stack(MACHINE, null, null);
        Stack named = new Stack(MACHINE, null, "Named blank");
        Stack generator = new Stack(MACHINE, "extrautils2:generator", null);
        Stack custom = new Stack(MACHINE, "extrautils2:generator", "Named generator");
        Stack crusher = new Stack(MACHINE, "extrautils2:crusher", null);
        Stack malformed = new Stack(MACHINE, "", null);
        Stack other = new Stack(OTHER, "extrautils2:generator", null);
        Stack[] inputs = {blank, named, generator, custom, crusher, malformed};
        int[] types = {0, 0, 1, 1, 2, 3};
        for (int i = 0; i < inputs.length; i++) {
            IInventoryDestination filter = MachineRecipes.filter(inputs[i], null);
            for (int j = 0; j < inputs.length; j++) {
                expect(MachineRecipes.matches(inputs[i], inputs[j]), types[i] == types[j]);
                expect(filter.canInsert(inputs[j]), types[i] == types[j]);
            }
            expect(filter.canInsert(other), false);
            expect(MachineRecipes.matches(inputs[i], other), false);
        }
        expect(MachineRecipes.matches(candidate -> true, generator), true);
        expect(MachineRecipes.matches(candidate -> false, blank), false);
        expect(MachineRecipes.matches(other, other), true);
        expect(MachineRecipes.matches(other, generator), false);
        IInventoryDestination previous = candidate -> candidate == custom;
        expect(MachineRecipes.filter(other, previous) == previous, true);
        expect(MachineRecipes.filter(other, null) == null, true);
        expect(MachineRecipes.filter(generator, previous).canInsert(custom), true);
        expect(MachineRecipes.filter(generator, previous).canInsert(generator), false);
        expect(MachineRecipes.filter(blank, previous).canInsert(custom), false);
        System.out.println("DJ2 machine recipe and JEI transfer controls passed");
    }
}
