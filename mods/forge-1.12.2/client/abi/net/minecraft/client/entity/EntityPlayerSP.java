/** Compile-only ABI; never included in a runtime JAR. */
package net.minecraft.client.entity;

import net.minecraft.entity.ai.attributes.IAttribute;
import net.minecraft.entity.ai.attributes.IAttributeInstance;
import net.minecraft.entity.player.InventoryPlayer;
import net.minecraft.inventory.Container;
import net.minecraft.inventory.EntityEquipmentSlot;
import net.minecraft.item.ItemStack;

public class EntityPlayerSP extends net.minecraft.entity.player.EntityPlayer {
    public float field_70138_W;
    public IAttributeInstance func_110148_a(IAttribute attribute) { throw new UnsupportedOperationException("ABI only"); }
    public InventoryPlayer field_71071_by;
    public Container field_71070_bA;
    public ItemStack func_184582_a(EntityEquipmentSlot slot) { throw new UnsupportedOperationException("ABI only"); }
    public boolean func_175149_v() { throw new UnsupportedOperationException("ABI only"); }
    public void func_71165_d(String message) { throw new UnsupportedOperationException("ABI only"); }
}
