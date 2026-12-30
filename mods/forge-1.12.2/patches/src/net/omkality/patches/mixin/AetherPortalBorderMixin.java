package net.omkality.patches.mixin;

import net.omkality.patches.NetherPortalBorder;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;
import org.spongepowered.asm.mixin.injection.ModifyArgs;
import org.spongepowered.asm.mixin.injection.Redirect;
import org.spongepowered.asm.mixin.injection.invoke.arg.Args;

@Mixin(targets = "com.gildedgames.the_aether.world.TeleporterAether", remap = false)
public abstract class AetherPortalBorderMixin {
    // With portalSpawn=false the native sky-fall path returns before both calls.
    @Redirect(method = "func_180266_a", at = @At(value = "INVOKE",
        target = "Lcom/gildedgames/the_aether/world/TeleporterAether;func_180620_b(Lnet/minecraft/entity/Entity;F)Z"),
        require = 2, allow = 2, remap = false)
    private boolean omkality$findPortal(@Coerce Object teleporter, @Coerce Object entity, float yaw)
            throws ReflectiveOperationException {
        return NetherPortalBorder.find(teleporter, entity, yaw, NetherPortalBorder.Kind.AETHER);
    }

    @ModifyArgs(method = "func_180620_b", at = @At(value = "INVOKE",
        target = "Lnet/minecraft/util/math/BlockPos;func_177982_a(III)Lnet/minecraft/util/math/BlockPos;"),
        require = 1, allow = 1, remap = false)
    private void omkality$clipColumn(Args offsets) {
        NetherPortalBorder.clipColumn(offsets);
    }

    @Redirect(method = "func_180620_b", at = @At(value = "INVOKE",
        target = "Lit/unimi/dsi/fastutil/longs/Long2ObjectMap;containsKey(J)Z"),
        require = 1, allow = 1, remap = false)
    private boolean omkality$useCached(@Coerce Object cache, long id) throws ReflectiveOperationException {
        return NetherPortalBorder.containsCached(cache, id);
    }

    @Redirect(method = "func_180620_b", at = @At(value = "INVOKE",
        target = "Lnet/minecraft/entity/Entity;func_70012_b(DDDFF)V"),
        require = 1, allow = 1, remap = false)
    private void omkality$entityExit(@Coerce Object entity, double x, double y, double z, float yaw, float pitch)
            throws ReflectiveOperationException {
        NetherPortalBorder.exit(entity, x, y, z, yaw, pitch, false);
    }

    @Redirect(method = "func_180620_b", at = @At(value = "INVOKE",
        target = "Lnet/minecraft/network/NetHandlerPlayServer;func_147364_a(DDDFF)V"),
        require = 1, allow = 1, remap = false)
    private void omkality$playerExit(@Coerce Object connection, double x, double y, double z, float yaw, float pitch)
            throws ReflectiveOperationException {
        NetherPortalBorder.exit(connection, x, y, z, yaw, pitch, true);
    }
}
