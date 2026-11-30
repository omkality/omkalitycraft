package net.omkality.patches;

import java.lang.invoke.MethodHandle;
import java.lang.invoke.MethodHandleProxies;
import java.lang.invoke.MethodHandles;
import java.lang.invoke.MethodType;

/** Keep authored polished andesite out of Chisel's ore predicate. */
public final class PolishedAndesite {
    private PolishedAndesite() {}

    static Object state() throws ReflectiveOperationException {
        Class<?> block = Class.forName("net.minecraft.block.Block");
        Object stone = Class.forName("net.minecraft.init.Blocks").getField("field_150348_b").get(null);
        return block.getMethod("func_176203_a", int.class).invoke(stone, 6);
    }

    /** Preserve Chisel's replacement decision for every other input state. */
    public static Object protect(Object original) throws ReflectiveOperationException {
        Class<?> predicate = Class.forName("com.google.common.base.Predicate");
        MethodType signature = MethodType.methodType(boolean.class, Object.class);
        MethodHandle delegate = MethodHandles.publicLookup().findVirtual(predicate, "apply", signature)
            .bindTo(original);
        MethodHandle allowed = MethodHandles.lookup().findStatic(PolishedAndesite.class, "otherState",
            signature.insertParameterTypes(0, Object.class)).bindTo(state());
        MethodHandle refuse = MethodHandles.dropArguments(MethodHandles.constant(boolean.class, false),
            0, Object.class);
        return MethodHandleProxies.asInterfaceInstance(predicate,
            MethodHandles.guardWithTest(allowed, delegate, refuse));
    }

    private static boolean otherState(Object andesite, Object current) {
        return !andesite.equals(current);
    }
}
