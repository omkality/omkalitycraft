package net.omkality.patches.mixin;

import com.llamalad7.mixinextras.injector.wrapoperation.Operation;
import com.llamalad7.mixinextras.injector.wrapoperation.WrapOperation;
import net.omkality.patches.IceikaSpawns;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Coerce;

@Mixin(targets = "net.minecraft.world.WorldEntitySpawner", remap = false)
public abstract class IceikaSpawnMixin {
    @WrapOperation(method = "func_77192_a(Lnet/minecraft/world/WorldServer;ZZZ)I",
        at = @At(value = "INVOKE", target = "Lnet/minecraft/entity/EnumCreatureType;func_75601_b()I"),
        require = 1, allow = 1, remap = false)
    private int omkality$iceikaCap(@Coerce Object type, Operation<Integer> original,
            @Coerce Object world) {
        return IceikaSpawns.cap(world, type, original.call(type));
    }
}
