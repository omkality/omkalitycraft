package net.omkality.client.mixin.chestsort;

import java.util.Map;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Pseudo;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfoReturnable;

/** Omit the Inventory Tweaks whole-container shortcut from the loaded bindings. */
@Pseudo
@Mixin(targets = "invtweaks.InvTweaksConfig", remap = false)
public abstract class BulkTransferShortcutMixin {
    @Inject(method = "getProperties(Ljava/lang/String;)Ljava/util/Map;", at = @At("RETURN"), remap = false)
    private void omkality$omitBulkTransfer(String prefix, CallbackInfoReturnable<Map<String, String>> callback) {
        // Inventory Tweaks returns a fresh map. Leave the player's config on disk alone.
        callback.getReturnValue().remove("shortcutKeyEverything");
    }
}
