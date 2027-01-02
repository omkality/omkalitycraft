package crafttweaker.api.item;

/** Compile-only CraftTweaker ingredient predicate. */
public interface IIngredient {
    boolean matches(IItemStack candidate);
}
