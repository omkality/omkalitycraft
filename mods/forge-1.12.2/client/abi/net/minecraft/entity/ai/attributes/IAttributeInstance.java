/** Compile-only ABI; never included in a runtime JAR. */
package net.minecraft.entity.ai.attributes;

import java.util.UUID;

public interface IAttributeInstance {
    double func_111125_b();
    AttributeModifier func_111127_a(UUID id);
}
