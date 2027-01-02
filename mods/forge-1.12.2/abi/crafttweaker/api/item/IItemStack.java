package crafttweaker.api.item;

/** Compile-only access to the wrapped Minecraft stack. */
public interface IItemStack extends IIngredient {
    Object getInternal();
}
