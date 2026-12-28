package net.omkality.terminalkey.mixin;

import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.util.EnumHand;
import net.minecraft.util.math.Vec3d;
import net.omkality.terminalkey.BoundPart;
import net.omkality.terminalkey.Access;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfoReturnable;

/** AE2 selects the clicked face and part before either activation callback runs. */
@Mixin(targets="appeng.parts.AEBasePart", remap=false)
public abstract class ActivationMixin {
    @Inject(method={"onActivate", "onShiftActivate"}, at=@At("HEAD"), cancellable=true,
            require=2, remap=false)
    private void omkKey$activate(EntityPlayer player, EnumHand hand, Vec3d hit,
                                CallbackInfoReturnable<Boolean> ci) {
        if (this instanceof BoundPart && Access.interact((BoundPart) this, player, hand)) {
            ci.setReturnValue(Boolean.TRUE);
        }
    }
}
