package net.omkality.terminalkey;

import appeng.parts.AEBasePart;
import io.netty.buffer.ByteBuf;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.WeakHashMap;
import net.minecraft.entity.player.EntityPlayerMP;
import net.minecraft.server.MinecraftServer;
import net.minecraft.tileentity.TileEntity;
import net.minecraft.util.EnumFacing;
import net.minecraft.util.math.BlockPos;
import net.minecraftforge.fml.common.FMLCommonHandler;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.common.gameevent.TickEvent;
import net.minecraftforge.fml.common.network.NetworkRegistry;
import net.minecraftforge.fml.common.network.simpleimpl.IMessage;
import net.minecraftforge.fml.common.network.simpleimpl.IMessageHandler;
import net.minecraftforge.fml.common.network.simpleimpl.MessageContext;
import net.minecraftforge.fml.common.network.simpleimpl.SimpleNetworkWrapper;
import net.minecraftforge.fml.relauncher.Side;
import net.omkality.terminalkey.client.TerminalKeyClient;

/** Bounded server-to-client snapshots. No client command or terminal lookup packet exists. */
@Mod.EventBusSubscriber(modid=TerminalKey.ID)
public final class Labels {
    private static final Set<BoundPart> TRACKED = Collections.newSetFromMap(new WeakHashMap<>());
    private static final Set<EntityPlayerMP> VISIBLE = Collections.newSetFromMap(new WeakHashMap<>());
    private static final int LIMIT = 256;
    private static SimpleNetworkWrapper channel;
    private static int wait;

    private Labels() {}

    static void init() {
        channel = NetworkRegistry.INSTANCE.newSimpleChannel(TerminalKey.ID);
        channel.registerMessage(Receiver.class, Snapshot.class, 0, Side.CLIENT);
    }

    static synchronized void reset() {
        TRACKED.clear();
        VISIBLE.clear();
        wait = 0;
    }

    /** Parts may be decoded during chunk loading, so only store a weak reference here. */
    public static synchronized void track(BoundPart part, boolean locked) {
        if (locked ? TRACKED.add(part) : TRACKED.remove(part)) wait = 0;
    }

    /** Sync within 16 blocks after an edit and once per second for approaching players. */
    @SubscribeEvent
    public static void tick(TickEvent.ServerTickEvent event) {
        if (event.phase != TickEvent.Phase.END) return;
        List<BoundPart> parts;
        synchronized (Labels.class) {
            if (wait-- > 0) return;
            wait = 19;
            parts = new ArrayList<>(TRACKED);
        }
        MinecraftServer server = FMLCommonHandler.instance().getMinecraftServerInstance();
        if (server == null || server.func_184103_al() == null) return;
        Map<EntityPlayerMP, Snapshot> packets = new IdentityHashMap<>();
        for (EntityPlayerMP player : server.func_184103_al().func_181057_v()) {
            packets.put(player, new Snapshot());
        }
        if (packets.isEmpty()) return;
        for (BoundPart part : parts) {
            TileEntity tile = Access.attached(part);
            if (tile == null || tile.func_145831_w().field_72995_K) continue;
            Reservation lock;
            try {
                lock = Access.refresh(part, tile);
            } catch (RuntimeException | LinkageError unavailable) {
                // Retry next second. A temporary outage must not remove the owner.
                continue;
            }
            if (lock == null) continue;
            for (EntityPlayerMP player : packets.keySet()) {
                Snapshot packet = packets.get(player);
                if (packet.labels.size() == LIMIT || tile.func_145831_w() != player.field_70170_p
                        || player.func_174831_c(tile.func_174877_v()) > 256.0) continue;
                packet.labels.add(new Badge(tile.func_174877_v(),
                    ((AEBasePart)part).getSide().getFacing(), lock.name));
            }
        }
        for (EntityPlayerMP player : packets.keySet()) {
            Snapshot packet = packets.get(player);
            if (packet.labels.isEmpty()) {
                if (!VISIBLE.remove(player)) continue;
            } else {
                VISIBLE.add(player);
            }
            packet.dimension = player.field_71093_bK;
            channel.sendTo(packet, player);
        }
    }

    private static final class Badge {
        final BlockPos pos;
        final EnumFacing facing;
        final String name;

        Badge(BlockPos pos, EnumFacing facing, String name) {
            this.pos = pos;
            this.facing = facing;
            this.name = name;
        }
    }

    /** Wire format carries a dimension and at most 256 nearby faces with short ASCII names. */
    public static final class Snapshot implements IMessage {
        private int dimension;
        private final List<Badge> labels = new ArrayList<>();

        @Override public void toBytes(ByteBuf out) {
            out.writeInt(dimension).writeShort(labels.size());
            for (Badge label : labels) {
                byte[] name = label.name.getBytes(StandardCharsets.US_ASCII);
                out.writeLong(label.pos.func_177986_g()).writeByte(label.facing.ordinal())
                    .writeByte(name.length).writeBytes(name);
            }
        }

        @Override public void fromBytes(ByteBuf in) {
            dimension = in.readInt();
            int count = in.readUnsignedShort();
            if (count > LIMIT) throw new IllegalArgumentException("Invalid label count");
            for (int i = 0; i < count; i++) {
                BlockPos pos = BlockPos.func_177969_a(in.readLong());
                int side = in.readUnsignedByte(), length = in.readUnsignedByte();
                if (side >= 6 || length < 1 || length > 16) throw new IllegalArgumentException("Invalid label");
                byte[] bytes = new byte[length];
                in.readBytes(bytes);
                String name = new String(bytes, StandardCharsets.US_ASCII);
                if (!Reservation.validName(name)) throw new IllegalArgumentException("Invalid name");
                labels.add(new Badge(pos, EnumFacing.values()[side], name));
            }
        }
    }

    /** Forge creates the handler on both sides. Only client messages can reach the renderer. */
    public static final class Receiver implements IMessageHandler<Snapshot, IMessage> {
        @Override public IMessage onMessage(Snapshot packet, MessageContext context) {
            if (context.side == Side.CLIENT) {
                FMLCommonHandler.instance().getWorldThread(context.netHandler).func_152344_a(() -> {
                    TerminalKeyClient.clear();
                    for (Badge entry : packet.labels) {
                        TerminalKeyClient.update(packet.dimension, entry.pos, entry.facing, entry.name);
                    }
                });
            }
            return null;
        }
    }
}
