package net.omkality.client.movement;

import java.lang.ref.WeakReference;
import java.util.UUID;
import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.entity.SharedMonsterAttributes;
import net.minecraft.entity.ai.attributes.AttributeModifier;
import net.minecraft.entity.ai.attributes.IAttributeInstance;
import net.minecraft.inventory.EntityEquipmentSlot;
import net.minecraft.item.ItemStack;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.common.gameevent.TickEvent;
import net.minecraftforge.fml.relauncher.Side;

/** Reconcile DivineRPG 1.7.1 Shadow step once per local player, after gear and speed sync. */
@Mod.EventBusSubscriber(modid = "omkalityclient", value = Side.CLIENT)
public final class ShadowStep {
    private static final UUID ARMOR_SPEED = UUID.fromString("2ae05d96-4b26-420b-8406-156e8febb45f");
    private static final float NORMAL_STEP = 0.6F;
    private static final float SHADOW_STEP = 1.625F;
    private static WeakReference<EntityPlayerSP> settled = new WeakReference<>(null);

    private ShadowStep() {}

    /** Wait for both packets in either order. Never retain the old world or update remote players. */
    @SubscribeEvent
    public static void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase == TickEvent.Phase.END) {
            update(Minecraft.func_71410_x().field_71439_g);
        }
    }

    static void update(EntityPlayerSP player) {
        if (player == null || player == settled.get() || player.func_175149_v()
                || !wears(player, EntityEquipmentSlot.HEAD, "divinerpg:shadow_helmet")
                || !wears(player, EntityEquipmentSlot.CHEST, "divinerpg:shadow_chestplate")
                || !wears(player, EntityEquipmentSlot.LEGS, "divinerpg:shadow_leggings")
                || !wears(player, EntityEquipmentSlot.FEET, "divinerpg:shadow_boots")) {
            return;
        }
        IAttributeInstance speed = player.func_110148_a(SharedMonsterAttributes.field_111263_d);
        AttributeModifier armor = speed == null ? null : speed.func_111127_a(ARMOR_SPEED);
        if (armor == null || armor.func_111169_c() != 0) {
            return;
        }
        // Match the exact float rounding in ArmorHandlers.speedUpAttribute, not potion speed.
        double base = speed.func_111125_b();
        if (!(base > 0) || armor.func_111164_d() != (float) (3.0 * base - base)) {
            return;
        }
        // With the modifier already present DivineRPG skips the callback that sets the step.
        // Leave other mods' heights intact and let DivineRPG handle removal and re-equipping.
        if (player.field_70138_W == NORMAL_STEP) {
            player.field_70138_W = SHADOW_STEP;
        }
        settled = new WeakReference<>(player);
    }

    private static boolean wears(EntityPlayerSP player, EntityEquipmentSlot slot, String id) {
        ItemStack stack = player.func_184582_a(slot);
        return !stack.func_190926_b() && id.equals(String.valueOf(stack.func_77973_b().getRegistryName()));
    }
}
