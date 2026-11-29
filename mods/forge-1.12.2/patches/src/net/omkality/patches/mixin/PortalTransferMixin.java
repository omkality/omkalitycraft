package net.omkality.patches.mixin;

import net.omkality.patches.NetherPortalBorder;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(targets = "net.minecraft.server.management.PlayerList", remap = false)
public abstract class PortalTransferMixin {
    private static final String TRANSFER = "transferEntityToWorld(Lnet/minecraft/entity/Entity;I"
        + "Lnet/minecraft/world/WorldServer;Lnet/minecraft/world/WorldServer;"
        + "Lnet/minecraftforge/common/util/ITeleporter;)V";

    @Inject(method = TRANSFER, at = @At("HEAD"), require = 1, allow = 1, remap = false)
    private void omkality$captureSourceFrame(@Coerce Object entity, int sourceId, @Coerce Object source,
                                           @Coerce Object destination, @Coerce Object teleporter,
                                           CallbackInfo callback) throws ReflectiveOperationException {
        NetherPortalBorder.capture(entity, source, destination, teleporter);
    }

    @Inject(method = TRANSFER, at = @At("RETURN"), require = 1, allow = 1, remap = false)
    private void omkality$releaseSourceFrame(CallbackInfo callback) {
        NetherPortalBorder.clearOrigin();
    }
}
