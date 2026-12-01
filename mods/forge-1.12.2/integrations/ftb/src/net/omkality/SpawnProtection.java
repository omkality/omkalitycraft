package net.omkality;

import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Map;
import java.util.WeakHashMap;
import com.feed_the_beast.ftblib.lib.data.ForgeTeam;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.entity.EntityEvent;
import net.minecraftforge.event.entity.living.LivingAttackEvent;
import net.minecraftforge.event.entity.living.LivingDestroyBlockEvent;
import net.minecraftforge.event.entity.player.PlayerInteractEvent;
import net.minecraftforge.event.world.BlockEvent;
import net.minecraftforge.fml.common.eventhandler.Event;
import net.minecraftforge.fml.common.eventhandler.EventPriority;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import org.apache.logging.log4j.Logger;

/** Apply spawn rules to the live server-owned FTB territory. */
public final class SpawnProtection {
    private static SpawnProtection active;
    private final ForgeTeam team;
    private final Logger log;
    private final Class<?> playerType, fakePlayer;
    private final Method breakPlayer, clickPlayer, breakWorld, clickWorld, breakPos, clickPos, send;
    private final Method entity, position, damageSource, trueSource, destroyedPos, trampler;
    private final Field entityWorld, remote;
    private final Constructor<?> message;
    private final Map<Object, Long> lastHint = new WeakHashMap<Object, Long>();
    private boolean reported;
    private boolean gameplayFailureReported;

    static void install(ForgeTeam team, Logger log) throws Exception {
        SpawnProtection protection = new SpawnProtection(team, log);
        MinecraftForge.EVENT_BUS.register(protection);
        active = protection;
    }

    private SpawnProtection(ForgeTeam team, Logger log) throws Exception {
        this.team = team;
        this.log = log;
        playerType = Class.forName("net.minecraft.entity.player.EntityPlayerMP");
        fakePlayer = Class.forName("net.minecraftforge.common.util.FakePlayer");
        breakPlayer = BlockEvent.BreakEvent.class.getMethod("getPlayer");
        clickPlayer = PlayerInteractEvent.class.getMethod("getEntityPlayer");
        breakWorld = BlockEvent.class.getMethod("getWorld");
        clickWorld = PlayerInteractEvent.class.getMethod("getWorld");
        breakPos = BlockEvent.class.getMethod("getPos");
        clickPos = PlayerInteractEvent.class.getMethod("getPos");
        send = playerType.getMethod("func_145747_a", Class.forName("net.minecraft.util.text.ITextComponent"));
        message = Class.forName("net.minecraft.util.text.TextComponentString").getConstructor(String.class);
        entity = EntityEvent.class.getMethod("getEntity");
        Class<?> entityType = entity.getReturnType();
        entityWorld = entityType.getField("field_70170_p");
        position = entityType.getMethod("func_180425_c");
        remote = entityWorld.getType().getField("field_72995_K");
        damageSource = LivingAttackEvent.class.getMethod("getSource");
        trueSource = damageSource.getReturnType().getMethod("func_76346_g");
        destroyedPos = LivingDestroyBlockEvent.class.getMethod("getPos");
        trampler = BlockEvent.FarmlandTrampleEvent.class.getMethod("getEntity");
    }

    @SubscribeEvent(priority = EventPriority.HIGHEST, receiveCanceled = true)
    public void onBreak(BlockEvent.BreakEvent event) {
        protect(event, breakPlayer, breakWorld, breakPos);
    }

    @SubscribeEvent(priority = EventPriority.HIGHEST, receiveCanceled = true)
    public void onClick(PlayerInteractEvent.LeftClickBlock event) {
        protect(event, clickPlayer, clickWorld, clickPos);
    }

    @SubscribeEvent(priority = EventPriority.HIGHEST)
    public void onPlayerDamage(LivingAttackEvent event) {
        try {
            Object victim = entity.invoke(event);
            if (!playerType.isInstance(victim) || fakePlayer.isInstance(victim)) return;
            Object attacker = trueSource.invoke(damageSource.invoke(event));
            if (attacker == victim || !playerType.isInstance(attacker) || fakePlayer.isInstance(attacker)) return;
            if (protectsBlock(entityWorld.get(victim), position.invoke(victim))
                || protectsBlock(entityWorld.get(attacker), position.invoke(attacker))) {
                event.setCanceled(true);
            }
        } catch (Exception failure) {
            event.setCanceled(gameplayFault(failure));
        }
    }

    @SubscribeEvent(priority = EventPriority.HIGHEST)
    public void onMobDestroy(LivingDestroyBlockEvent event) {
        try {
            if (protectsBlock(entityWorld.get(entity.invoke(event)), destroyedPos.invoke(event))) {
                event.setCanceled(true);
            }
        } catch (Exception failure) {
            event.setCanceled(gameplayFault(failure));
        }
    }

    @SubscribeEvent(priority = EventPriority.HIGHEST)
    public void onMobTrample(BlockEvent.FarmlandTrampleEvent event) {
        try {
            if (!playerType.isInstance(trampler.invoke(event))
                && protectsBlock(breakWorld.invoke(event), breakPos.invoke(event))) {
                event.setCanceled(true);
            }
        } catch (Exception failure) {
            event.setCanceled(gameplayFault(failure));
        }
    }

    /** Test the actual target block, including Enderman actions across a chunk edge. */
    public static boolean protectsBlock(Object world, Object pos) {
        if (active == null) return false;
        try {
            return !active.remote.getBoolean(world)
                && FtbClaimDomains.owner(FtbClaimDomains.flush(), world, pos) == active.team;
        } catch (Exception failure) {
            return active.gameplayFault(failure);
        }
    }

    private boolean gameplayFault(Exception failure) {
        if (!gameplayFailureReported) log.error("Spawn gameplay protection lookup failed", failure);
        gameplayFailureReported = true;
        return true;
    }

    private void protect(Event event, Method actor, Method level, Method position) {
        try {
            Object player = actor.invoke(event);
            if (!playerType.isInstance(player) || fakePlayer.isInstance(player)) return;
            Object world = level.invoke(event), pos = position.invoke(event);
            if (FtbClaimDomains.owner(FtbClaimDomains.flush(), world, pos) != team) return;
            event.setCanceled(true);
            long now = System.nanoTime();
            Long last = lastHint.get(player);
            if (last == null || now - last >= 3000000000L) {
                lastHint.put(player, now);
                send.invoke(player, message.newInstance(
                    "Вы на территории спавна. Чтобы найти место для игры, введите /rtp."));
            }
        } catch (Exception failure) {
            if (!reported) log.error("Could not show the spawn protection hint", failure);
            reported = true;
        }
    }
}
