package net.omkality.terminalkey;

import appeng.api.parts.IPartHost;
import appeng.container.AEBaseContainer;
import appeng.core.sync.GuiBridge;
import appeng.parts.AEBasePart;
import appeng.parts.reporting.PartCraftingTerminal;
import com.feed_the_beast.ftblib.lib.data.ForgePlayer;
import com.feed_the_beast.ftblib.lib.data.ForgeTeam;
import com.feed_the_beast.ftblib.lib.data.Universe;
import com.feed_the_beast.ftblib.lib.math.ChunkDimPos;
import com.feed_the_beast.ftbutilities.data.ClaimedChunks;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.entity.player.EntityPlayerMP;
import net.minecraft.inventory.Container;
import net.minecraft.tileentity.TileEntity;
import net.minecraft.util.EnumHand;
import net.minecraft.util.math.BlockPos;
import net.minecraft.util.text.TextComponentTranslation;
import net.minecraftforge.common.util.FakePlayer;
import net.minecraftforge.event.entity.player.PlayerContainerEvent;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.omkality.terminalkey.Reservation.Action;

/** Authoritative decisions run during AE2 activation on the game thread only. */
@Mod.EventBusSubscriber(modid=TerminalKey.ID)
public final class Access {
    private Access() {}

    static TileEntity attached(BoundPart bound) {
        AEBasePart part = (AEBasePart)bound;
        IPartHost host = part.getHost();
        if (host == null || part.getSide() == null || host.getPart(part.getSide()) != part) return null;
        TileEntity tile = host.getTile();
        if (tile == null || tile.func_145837_r() || tile.func_145831_w() == null) return null;
        BlockPos pos = tile.func_174877_v();
        return tile.func_145831_w().func_175667_e(pos) && tile.func_145831_w().func_175625_s(pos) == tile
            ? tile : null;
    }

    private static Object target(Container menu) {
        return menu instanceof AEBaseContainer ? ((AEBaseContainer) menu).getTarget() : null;
    }

    private static boolean busy(EntityPlayer player, BoundPart part) {
        for (EntityPlayer other : player.field_70170_p.field_73010_i) {
            if (other != player && target(other.field_71070_bA) == part) return true;
        }
        return false;
    }

    private static ForgeTeam team(BlockPos pos, int dimension) {
        if (!Universe.loaded() || !ClaimedChunks.isActive() || ClaimedChunks.instance == null
                || ClaimedChunks.instance.universe != Universe.get()) {
            throw new IllegalStateException("FTB claims unavailable");
        }
        ClaimedChunks.instance.processQueue();
        return ClaimedChunks.instance.getChunkTeam(new ChunkDimPos(pos, dimension));
    }

    private static boolean member(ForgeTeam team, ForgePlayer user) {
        return user != null && !user.isFake() && team != null && team.isValid()
            && (team.isMember(user) || team.isOwner(user));
    }

    private static void set(BoundPart part, Reservation next) {
        ((AEBasePart)part).getHost().markForSave();
        part.omkKey$set(next);
    }

    private static Reservation validate(BoundPart part, ForgeTeam team) {
        Reservation current = part.omkKey$get();
        if (current != null) {
            ForgePlayer owner = Universe.get().getPlayer(current.owner);
            if (team == null || team.getUID() != current.team || !member(team, owner)) {
                set(part, null);
                TileEntity tile = attached(part);
                if (tile != null) {
                    for (EntityPlayer player : tile.func_145831_w().field_73010_i) {
                        if (player instanceof EntityPlayerMP && target(player.field_71070_bA) == part) {
                            ((EntityPlayerMP)player).func_71053_j();
                            tell(player, "changed");
                        }
                    }
                }
                return null;
            }
        }
        return current;
    }

    /** An unavailable claim service must not erase a saved binding. */
    static Reservation refresh(BoundPart part, TileEntity tile) {
        return validate(part, team(tile.func_174877_v(),
            tile.func_145831_w().field_73011_w.getDimension()));
    }

    private static boolean tell(EntityPlayer player, String message, Object... args) {
        player.func_146105_b(new TextComponentTranslation("omkterminalkey." + message, args), true);
        return true;
    }

    /** Return true to consume an activation, false to continue through normal AE2 checks. */
    public static boolean interact(BoundPart part, EntityPlayer player, EnumHand hand) {
        boolean key = player.func_184586_b(hand).func_77973_b() == TerminalKey.KEY;
        if (player.field_70170_p.field_72995_K) return key;
        if (!key && part.omkKey$get() == null) return false;
        if (!(player instanceof EntityPlayerMP) || player instanceof FakePlayer || player.func_175149_v()) return true;
        try {
            TileEntity tile = attached(part);
            if (tile == null || tile.func_145831_w() != player.field_70170_p
                    || player.func_174831_c(tile.func_174877_v()) > 64.0) return true;
            ForgeTeam team = team(tile.func_174877_v(), player.field_71093_bK);
            Reservation lock = validate(part, team);
            ForgePlayer user = Universe.get().getPlayer(player.func_110124_au());
            boolean allowed = member(team, user);
            Action action = Reservation.decide(lock, player.func_110124_au(), allowed,
                allowed && team.isOwner(user), key, player.func_70093_af(),
                key && lock == null && busy(player, part));
            switch (action) {
                case OPEN:
                    return false;
                case BIND:
                    if (((PartCraftingTerminal)part).getGui(player) != GuiBridge.GUI_CRAFTING_TERMINAL) {
                        return tell(player, "no_crafting");
                    }
                    set(part, new Reservation(player.func_110124_au(),
                        player.func_146103_bH().getName(), team.getUID()));
                    return tell(player, "bound");
                case RELEASE:
                    set(part, null);
                    return tell(player, "released");
                case UNBOUND:
                    return tell(player, "unbound");
                case BUSY:
                    return tell(player, "busy");
                case ALREADY_MINE:
                    return tell(player, "mine");
                case OCCUPIED:
                    return tell(player, "occupied", lock.name);
                default:
                    return tell(player, "denied");
            }
        } catch (RuntimeException | LinkageError failure) {
            return tell(player, "unavailable");
        }
    }

    /** Catch indirect menu transitions that do not pass through a normal right click. */
    @SubscribeEvent
    public static void onOpen(PlayerContainerEvent.Open event) {
        EntityPlayer player = event.getEntityPlayer();
        if (!(player instanceof EntityPlayerMP) || player.field_70170_p.field_72995_K) return;
        Object target = target(event.getContainer());
        if (target instanceof BoundPart && ((BoundPart)target).omkKey$get() != null) {
            BoundPart part = (BoundPart)target;
            try {
                TileEntity tile = attached(part);
                if (tile == null || tile.func_145831_w() != player.field_70170_p) {
                    ((EntityPlayerMP)player).func_71053_j();
                    return;
                }
                Reservation lock = refresh(part, tile);
                if (lock != null && !lock.owner.equals(player.func_110124_au())) {
                    ((EntityPlayerMP)player).func_71053_j();
                    tell(player, "occupied", lock.name);
                }
            } catch (RuntimeException | LinkageError failure) {
                ((EntityPlayerMP)player).func_71053_j();
                tell(player, "unavailable");
            }
        }
    }
}
