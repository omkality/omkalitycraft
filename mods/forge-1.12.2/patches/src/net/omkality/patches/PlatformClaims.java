package net.omkality.patches;

import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import net.minecraftforge.fml.common.Loader;

/** A player still belongs to the source world at preflight. Check destination ownership directly. */
final class PlatformClaims {
    private static Method active, flush, owner;
    private static Field instance;
    private static Constructor<?> chunk;

    static void install() throws Exception {
        if (!Loader.isModLoaded("ftbutilities")) return;
        String claims = "com.feed_the_beast.ftbutilities.data.ClaimedChunks";
        String pos = "com.feed_the_beast.ftblib.lib.math.ChunkDimPos";
        VerifiedArtifacts.requireClass(claims, "ftbutilities.5.4.1.131");
        VerifiedArtifacts.requireClass(pos, "ftblib.5.4.7.2");
        Class<?> c = Class.forName(claims), p = Class.forName(pos);
        active = c.getMethod("isActive");
        instance = c.getField("instance");
        flush = c.getMethod("processQueue");
        owner = c.getMethod("getChunkTeam", p);
        chunk = p.getConstructor(int.class, int.class, int.class);
    }

    static boolean free(int dim, int x, int z) throws Exception {
        if (active == null || !(boolean) active.invoke(null)) return false;
        Object claims = instance.get(null);
        if (claims == null) return false;
        flush.invoke(claims);
        for (int cx = (x - 3) >> 4; cx <= (x + 3) >> 4; cx++) {
            for (int cz = (z - 3) >> 4; cz <= (z + 3) >> 4; cz++) {
                if (owner.invoke(claims, chunk.newInstance(cx, cz, dim)) != null) return false;
            }
        }
        return true;
    }

    private PlatformClaims() {}
}
