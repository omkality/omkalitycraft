package net.omkality.terminalkey;

import java.util.Collections;
import java.util.List;
import zone.rong.mixinbooter.ILateMixinLoader;

/** Attach to the actual AE2 part, after mod discovery. */
public final class LateLoader implements ILateMixinLoader {
    @Override public List<String> getMixinConfigs() {
        return Collections.singletonList("mixins.omkterminalkey.json");
    }
}
