package net.omkality.patches.mixin;

import net.omkality.patches.NetherPortalBorder;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.ModifyArg;

/** Only the existing VetheaBedPos write, never the dimension inventory or the new spawn. */
@Mixin(targets = "divinerpg.utils.portals.VetheaPortal", remap = false)
public abstract class VetheaPortalMixin {
    @ModifyArg(method = "placeEntity", at = @At(value = "INVOKE",
        target = "Lnet/minecraft/nbt/NBTTagCompound;func_74772_a(Ljava/lang/String;J)V"),
        index = 1, require = 1, allow = 1, remap = false)
    private long omkality$keepBed(long position) {
        return NetherPortalBorder.vetheaBed(position);
    }
}
