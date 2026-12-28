package net.omkality.terminalkey.mixin;

import java.util.UUID;
import net.minecraft.nbt.NBTTagCompound;
import net.omkality.terminalkey.BoundPart;
import net.omkality.terminalkey.Labels;
import net.omkality.terminalkey.Reservation;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Unique;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/** Store the binding in this face's own extra tag. Dismantling drops no owner metadata. */
@Mixin(targets="appeng.parts.reporting.PartCraftingTerminal", remap=false)
public abstract class CraftingPartMixin implements BoundPart {
    @Unique private Reservation omkKey$owner;

    public Reservation omkKey$get() { return omkKey$owner; }
    public void omkKey$set(Reservation owner) {
        omkKey$owner = owner;
        Labels.track(this, owner != null);
    }

    @Inject(method="writeToNBT", at=@At("RETURN"), remap=false)
    private void omkKey$write(NBTTagCompound tag, CallbackInfo ci) {
        if (omkKey$owner == null) {
            tag.func_82580_o("omkterminalkey");
            return;
        }
        NBTTagCompound value = new NBTTagCompound();
        value.func_74778_a("owner", omkKey$owner.owner.toString());
        value.func_74778_a("name", omkKey$owner.name);
        value.func_74777_a("team", omkKey$owner.team);
        tag.func_74782_a("omkterminalkey", value);
    }

    @Inject(method="readFromNBT", at=@At("RETURN"), remap=false)
    private void omkKey$read(NBTTagCompound tag, CallbackInfo ci) {
        Reservation owner = null;
        if (tag.func_150297_b("omkterminalkey", 10)) {
            NBTTagCompound value = tag.func_74775_l("omkterminalkey");
            String id = value.func_74779_i("owner");
            String name = value.func_74779_i("name");
            if (value.func_150297_b("team", 2) && Reservation.validName(name) && id.length() == 36) {
                try {
                    UUID ownerId = UUID.fromString(id);
                    if (ownerId.toString().equals(id)) {
                        owner = new Reservation(ownerId, name, value.func_74765_d("team"));
                    }
                } catch (IllegalArgumentException ignored) {
                    // Damaged personal metadata must not prevent AE2 loading a chunk.
                }
            }
        }
        omkKey$set(owner);
    }
}
