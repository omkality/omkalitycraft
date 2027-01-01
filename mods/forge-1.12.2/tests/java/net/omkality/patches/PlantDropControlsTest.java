package net.omkality.patches;

import java.lang.reflect.Method;
import net.minecraft.entity.item.EntityItem;
import net.omkality.patches.mixin.PlantDropMixin;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/** Exercise the actual cancellation decision on the compile-only ABI without a game JVM. */
public final class PlantDropControlsTest extends PlantDropMixin {
    private static final class ModdedDrop extends EntityItem {}
    private static final class OtherEntity {}

    private void check(Method hook, Object entity, boolean expected) throws Exception {
        CallbackInfo callback = new CallbackInfo("func_180634_a", true);
        hook.invoke(this, null, null, null, entity, callback);
        if (callback.isCancelled() != expected) throw new AssertionError("Wrong collision scope: " + entity);
    }

    /** Only dropped items (including mod subclasses) may bypass a plant's damage call. */
    public static void main(String[] args) throws Exception {
        Method hook = PlantDropMixin.class.getDeclaredMethod("omkality$keepDroppedItems",
            Object.class, Object.class, Object.class, Object.class, CallbackInfo.class);
        hook.setAccessible(true);
        PlantDropControlsTest test = new PlantDropControlsTest();
        test.check(hook, new ModdedDrop(), true);
        test.check(hook, new OtherEntity(), false);
        test.check(hook, null, false);
        System.out.println("DJ2 plant drop collision controls passed");
    }
}
