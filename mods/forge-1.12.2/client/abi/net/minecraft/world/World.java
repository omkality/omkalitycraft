package net.minecraft.world;

import net.minecraft.block.state.IBlockState;
import net.minecraft.util.math.BlockPos;

/** Compile-only client world ABI. Excluded from the client JAR. */
public abstract class World {
    /** Read the currently visible block state at the given position. */
    public IBlockState func_180495_p(BlockPos pos) { throw new UnsupportedOperationException("ABI only"); }
}
