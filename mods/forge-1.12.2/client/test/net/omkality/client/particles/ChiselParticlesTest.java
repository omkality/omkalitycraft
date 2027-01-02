package net.omkality.client.particles;

import com.llamalad7.mixinextras.injector.wrapoperation.Operation;
import java.lang.reflect.Method;
import java.util.Arrays;
import net.minecraft.block.Block;
import net.minecraft.block.state.IBlockState;
import net.minecraft.client.particle.ParticleManager;
import net.minecraft.util.ResourceLocation;
import net.minecraft.util.math.BlockPos;
import net.minecraft.world.World;
import net.omkality.client.mixin.chisel.ChiselBreakParticlesMixin;

/** Exercise the compiled Forge hook under both delivery orders, including non-Chisel controls. */
public final class ChiselParticlesTest {
    private static final IBlockState RAW = new IBlockState() {};
    private static final IBlockState AIR = new IBlockState() {};
    private static final IBlockState OTHER_VARIANT = new IBlockState() {};
    private static int checks;

    private static void verify(Method hook, String name, IBlockState visible,
            boolean delegate, boolean originalResult) throws ReflectiveOperationException {
        ResourceLocation id = new ResourceLocation() {
            @Override public String toString() { return name; }
        };
        Block block = new Block() {
            @Override public ResourceLocation getRegistryName() { return name == null ? null : id; }
        };
        BlockPos pos = new BlockPos();
        World world = new World() {
            @Override public IBlockState func_180495_p(BlockPos at) {
                if (at != pos || visible == null) throw new AssertionError("Unexpected lookup for " + name);
                return visible;
            }
        };
        ParticleManager particles = new ParticleManager();
        int[] calls = {0};
        Operation<Boolean> normalEffects = args -> {
            if (!Arrays.equals(args, new Object[]{block, world, pos, particles})) {
                throw new AssertionError("Changed Forge arguments for " + name);
            }
            calls[0]++;
            return originalResult;
        };
        boolean handled = (boolean) hook.invoke(new ChiselBreakParticlesMixin() {},
            block, world, pos, particles, normalEffects, pos, RAW);
        if (calls[0] != (delegate ? 1 : 0) || handled != (delegate && originalResult)) {
            throw new AssertionError("Wrong particle source for " + name);
        }
        checks++;
    }

    /** Verify that only stale Chisel events fall back to Forge's event state. */
    public static void main(String[] args) throws ReflectiveOperationException {
        Method hook = ChiselBreakParticlesMixin.class.getDeclaredMethod("omkality$keepBrokenVariant",
            Block.class, World.class, BlockPos.class, ParticleManager.class, Operation.class,
            BlockPos.class, IBlockState.class);
        hook.setAccessible(true);
        for (String id : new String[]{"chisel:marble", "chisel:limestone", "chisel:glasspanedyedred"}) {
            verify(hook, id, AIR, false, true);
            verify(hook, id, OTHER_VARIANT, false, true);
            verify(hook, id, RAW, true, true);
            verify(hook, id, RAW, true, false);
        }
        for (String id : new String[]{null, "minecraft:stone", "chiselsandbits:chiseled_rock", "other:chisel"}) {
            verify(hook, id, null, true, true);
            verify(hook, id, null, true, false);
        }
        System.out.println("Chisel break particle checks=" + checks);
    }
}
