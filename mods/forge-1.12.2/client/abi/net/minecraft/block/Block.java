package net.minecraft.block;

import net.minecraft.util.ResourceLocation;

/** Compile-only Forge registry ABI. Excluded from the client JAR. */
public class Block {
    /** Inherited from IForgeRegistryEntry.Impl at runtime. */
    public ResourceLocation getRegistryName() { throw new UnsupportedOperationException("ABI only"); }
}
