package net.omkality.client.movement;

import java.util.EnumMap;
import java.util.UUID;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.entity.ai.attributes.AttributeModifier;
import net.minecraft.entity.ai.attributes.IAttribute;
import net.minecraft.entity.ai.attributes.IAttributeInstance;
import net.minecraft.inventory.EntityEquipmentSlot;
import net.minecraft.item.Item;
import net.minecraft.item.ItemStack;
import net.minecraft.util.ResourceLocation;

/** Exercise respawn and independent equipment and attribute sync against the client ABI. */
public final class ShadowStepTest {
    private static int checks;

    private static final class Speed extends AttributeModifier implements IAttributeInstance {
        UUID id = UUID.fromString("2ae05d96-4b26-420b-8406-156e8febb45f");
        int operation;
        double amount = 0.2F;

        @Override public double func_111125_b() { return 0.1; }
        @Override public AttributeModifier func_111127_a(UUID key) { return key.equals(id) ? this : null; }
        @Override public int func_111169_c() { return operation; }
        @Override public double func_111164_d() { return amount; }
    }

    private static ItemStack piece(String id) {
        ResourceLocation name = new ResourceLocation() {
            @Override public String toString() { return id; }
        };
        Item item = new Item() {
            @Override public ResourceLocation getRegistryName() { return name; }
        };
        return new ItemStack() {
            @Override public boolean func_190926_b() { return id == null; }
            @Override public Item func_77973_b() { return item; }
        };
    }

    private static final class Player extends EntityPlayerSP {
        final EnumMap<EntityEquipmentSlot, ItemStack> gear = new EnumMap<>(EntityEquipmentSlot.class);
        Speed speed = new Speed();
        boolean spectator;

        Player() {
            field_70138_W = 0.6F;
            gear.put(EntityEquipmentSlot.HEAD, piece("divinerpg:shadow_helmet"));
            gear.put(EntityEquipmentSlot.CHEST, piece("divinerpg:shadow_chestplate"));
            gear.put(EntityEquipmentSlot.LEGS, piece("divinerpg:shadow_leggings"));
            gear.put(EntityEquipmentSlot.FEET, piece("divinerpg:shadow_boots"));
        }

        @Override public boolean func_175149_v() { return spectator; }
        @Override public ItemStack func_184582_a(EntityEquipmentSlot slot) { return gear.get(slot); }
        @Override public IAttributeInstance func_110148_a(IAttribute attribute) { return speed; }

        void expect(String scenario, float height) {
            ShadowStep.update(this);
            if (field_70138_W != height) throw new AssertionError(scenario + " got " + field_70138_W);
            checks++;
        }
    }

    /** Check one-shot recovery and exclusions without starting Minecraft. */
    public static void main(String[] args) {
        ShadowStep.update(null);
        Player original = new Player();
        original.field_70138_W = 1.625F;
        original.expect("already active", 1.625F);
        Player next = new Player();
        next.speed = original.speed;
        next.expect("new player with synced speed", 1.625F);
        next.field_70138_W = 0.6F;
        next.expect("do not continually force step", 0.6F);
        next.gear.put(EntityEquipmentSlot.HEAD, piece(null));
        next.expect("removed helmet", 0.6F);

        for (EntityEquipmentSlot slot : original.gear.keySet()) {
            Player delayed = new Player();
            delayed.gear.put(slot, piece(null));
            delayed.expect("missing " + slot, 0.6F);
            delayed.gear.put(slot, piece("minecraft:iron_helmet"));
            delayed.expect("wrong " + slot, 0.6F);
            delayed.gear.put(slot, original.gear.get(slot));
            delayed.expect("last piece " + slot, 1.625F);
        }

        Player delayed = new Player();
        delayed.speed = null;
        delayed.expect("speed pending", 0.6F);
        delayed.speed = new Speed();
        delayed.speed.id = new UUID(0, 0);
        delayed.expect("unrelated modifier", 0.6F);
        delayed.speed = new Speed();
        delayed.speed.operation = 1;
        delayed.expect("wrong operation", 0.6F);
        delayed.speed.operation = 0;
        delayed.speed.amount = 0.2;
        delayed.expect("wrong rounding", 0.6F);
        delayed.speed.amount = 0.2F;
        delayed.expect("speed synced", 1.625F);

        Player other = new Player();
        other.spectator = true;
        other.expect("spectator", 0.6F);
        other.spectator = false;
        other.field_70138_W = 0.60001F;
        other.expect("another mod owns step", 0.60001F);
        System.out.println("shadow step checks=" + checks);
    }
}
