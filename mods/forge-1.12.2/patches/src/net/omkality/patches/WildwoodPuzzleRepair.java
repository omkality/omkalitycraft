package net.omkality.patches;

import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Iterator;
import java.util.List;
import java.util.stream.Stream;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.CommandEvent;
import net.minecraftforge.fml.common.Loader;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import org.apache.logging.log4j.Logger;

/** Restore generated limestone damage before the stock Wildwood puzzle reads its model. */
public final class WildwoodPuzzleRepair {
    private static final int WILDWOOD = 421;
    private static final String DUNGEON = "dolphinman_Wildwood_Dungeon_FloatingIsland";
    private static final String PREVIEW = "clone ~3 ~-7 ~-8 ~11 ~-3 ~-2 ~-7 ~-1 ~-8 filtered replace minecraft:stone";
    private static final String CHECK = "testforblocks ~-1 ~-7 ~-8 ~7 ~-3 ~-3 ~-1 ~-1 ~-8";
    private static final String[] PREVIEW_ARGUMENTS = PREVIEW.substring(PREVIEW.indexOf(' ') + 1).split(" ");
    private static final String[] CHECK_ARGUMENTS = CHECK.substring(CHECK.indexOf(' ') + 1).split(" ");

    private final Logger log;
    private final Class<?> logicType, commandTileType, genericType, entryType;
    private final Field provider, minX, minY, minZ, maxX, maxY, maxZ;
    private final Method getSender, getCommand, commandName, senderWorld, senderPos, offset;
    private final Method x, y, z, dimension, areaLoaded, state, setState, tile, logic, command;
    private final Method stateBlock, registryName, metadata, worldData, entriesAt, structureId, bounds;
    private final Method activeStructure, blockCollection, templateState;
    private final Constructor<?> blockPos;
    private final Object structureRegistry, andesite, air;
    private Object lastTemplate;
    private List<Object> model;
    private boolean reported;

    /** Bind the repair to the reviewed Chisel and Recurrent Complex versions. */
    public static void install(Logger log) throws Exception {
        if (!Loader.isModLoaded("chisel")) return;
        VerifiedArtifacts.requireClass("team.chisel.common.util.GenerationHandler", "chisel.1.0.2.45");
        if (!Loader.isModLoaded("reccomplex")) return;
        VerifiedArtifacts.requireClass(
            "ivorius.reccomplex.world.gen.feature.WorldStructureGenerationData", "reccomplex.1.4.8.6");
        VerifiedArtifacts.requireClass("ivorius.ivtoolkit.blocks.IvBlockCollection", "ivtoolkit.1.3.3");
        MinecraftForge.EVENT_BUS.register(new WildwoodPuzzleRepair(log));
    }

    private WildwoodPuzzleRepair(Logger log) throws ReflectiveOperationException {
        this.log = log;
        Class<?> world = Class.forName("net.minecraft.world.World");
        Class<?> pos = Class.forName("net.minecraft.util.math.BlockPos");
        Class<?> block = Class.forName("net.minecraft.block.Block");
        Class<?> blockState = Class.forName("net.minecraft.block.state.IBlockState");
        Class<?> box = Class.forName("net.minecraft.world.gen.structure.StructureBoundingBox");
        Class<?> sender = Class.forName("net.minecraft.command.ICommandSender");
        Class<?> data = Class.forName("ivorius.reccomplex.world.gen.feature.WorldStructureGenerationData");
        Class<?> registry = Class.forName("ivorius.reccomplex.world.gen.feature.structure.StructureRegistry");
        genericType = Class.forName("ivorius.reccomplex.world.gen.feature.structure.generic.GenericStructure");
        entryType = Class.forName(data.getName() + "$StructureEntry");
        logicType = Class.forName("net.minecraft.tileentity.CommandBlockBaseLogic");
        commandTileType = Class.forName("net.minecraft.tileentity.TileEntityCommandBlock");

        provider = world.getField("field_73011_w");
        dimension = provider.getType().getMethod("getDimension");
        getSender = CommandEvent.class.getMethod("getSender");
        getCommand = CommandEvent.class.getMethod("getCommand");
        commandName = Class.forName("net.minecraft.command.ICommand").getMethod("func_71517_b");
        senderWorld = sender.getMethod("func_130014_f_");
        senderPos = sender.getMethod("func_180425_c");
        blockPos = pos.getConstructor(int.class, int.class, int.class);
        offset = pos.getMethod("func_177982_a", int.class, int.class, int.class);
        x = pos.getMethod("func_177958_n");
        y = pos.getMethod("func_177956_o");
        z = pos.getMethod("func_177952_p");
        areaLoaded = world.getMethod("func_175707_a", pos, pos);
        state = world.getMethod("func_180495_p", pos);
        setState = world.getMethod("func_180501_a", pos, blockState, int.class);
        tile = world.getMethod("func_175625_s", pos);
        logic = commandTileType.getMethod("func_145993_a");
        command = logicType.getMethod("func_145753_i");
        stateBlock = blockState.getMethod("func_177230_c");
        registryName = block.getMethod("getRegistryName");
        metadata = block.getMethod("func_176201_c", blockState);
        worldData = data.getMethod("get", world);
        entriesAt = data.getMethod("entriesAt", pos);
        structureId = entryType.getMethod("getStructureID");
        bounds = entryType.getMethod("getBoundingBox");
        minX = box.getField("field_78897_a");
        minY = box.getField("field_78895_b");
        minZ = box.getField("field_78896_c");
        maxX = box.getField("field_78893_d");
        maxY = box.getField("field_78894_e");
        maxZ = box.getField("field_78892_f");
        structureRegistry = registry.getField("INSTANCE").get(null);
        activeStructure = registry.getMethod("getActive", String.class);
        blockCollection = genericType.getMethod("blockCollection");
        templateState = blockCollection.getReturnType().getMethod("getBlockState", pos);
        andesite = PolishedAndesite.state();
        Object airBlock = Class.forName("net.minecraft.init.Blocks").getField("field_150350_a").get(null);
        air = block.getMethod("func_176223_P").invoke(airBlock);
    }

    /** Intercept the existing command-block reads without changing their result logic. */
    @SubscribeEvent
    public void beforePuzzleCommand(CommandEvent event) {
        try {
            Object sender = getSender.invoke(event);
            if (!logicType.isInstance(sender)) return;
            String[] arguments = event.getParameters();
            if (Arrays.equals(arguments, PREVIEW_ARGUMENTS)
                    && "clone".equals(commandName.invoke(getCommand.invoke(event)))) {
                repair(sender, 17);
            } else if (Arrays.equals(arguments, CHECK_ARGUMENTS)
                    && "testforblocks".equals(commandName.invoke(getCommand.invoke(event)))) {
                repair(sender, 21);
            }
        } catch (ReflectiveOperationException | RuntimeException failure) {
            if (!reported) {
                reported = true;
                log.warn("Could not inspect the Wildwood puzzle", failure);
            }
        }
    }

    private void repair(Object sender, int commandX) throws ReflectiveOperationException {
        Object world = senderWorld.invoke(sender);
        if ((int) dimension.invoke(provider.get(world)) != WILDWOOD) return;
        Object pos = senderPos.invoke(sender);
        Object origin = offset.invoke(pos, -commandX, -21, -20);
        if (!(boolean) areaLoaded.invoke(world, offset.invoke(origin, 10, 14, 12),
                offset.invoke(origin, 28, 24, 20))) return;
        Object preview = stockLogic(world, offset.invoke(origin, 17, 21, 20), PREVIEW);
        Object check = stockLogic(world, offset.invoke(origin, 21, 21, 20), CHECK);
        if (preview == null || check == null || sender != (commandX == 17 ? preview : check)
                || !isRegisteredDungeon(world, pos, origin)) return;
        List<Object> expected = expectedModel();
        if (expected == null) return;

        List<Object> repairs = new ArrayList<>();
        int index = 0;
        for (int dx = 20; dx <= 28; dx++) {
            for (int dy = 14; dy <= 18; dy++) {
                for (int dz = 12; dz <= 17; dz++) {
                    Object source = offset.invoke(origin, dx, dy, dz);
                    Object modelBlock = expected.get(index++);
                    if (!plan(world, source, modelBlock, repairs)) return;
                    Object display = offset.invoke(origin, dx - 10, dy + 6, dz);
                    if (!plan(world, display, modelBlock, repairs)) return;
                }
            }
        }
        int restored = 0;
        for (Object replacement : repairs) {
            if ((boolean) setState.invoke(world, replacement, andesite, 2)) restored++;
        }
        if (restored > 0) {
            log.info("Restored {} Wildwood puzzle blocks at {}, {}, {}", restored,
                x.invoke(origin), y.invoke(origin), z.invoke(origin));
        }
    }

    private Object stockLogic(Object world, Object point, String expected) throws ReflectiveOperationException {
        Object blockEntity = tile.invoke(world, point);
        if (!commandTileType.isInstance(blockEntity)) return null;
        Object binding = logic.invoke(blockEntity);
        Object actual = command.invoke(binding);
        return expected.equals(actual) || ("/" + expected).equals(actual) ? binding : null;
    }

    private boolean isRegisteredDungeon(Object world, Object point, Object origin)
            throws ReflectiveOperationException {
        int ox = (int) x.invoke(origin), oy = (int) y.invoke(origin), oz = (int) z.invoke(origin);
        try (Stream<?> matches = (Stream<?>) entriesAt.invoke(worldData.invoke(null, world), point)) {
            for (Iterator<?> it = matches.iterator(); it.hasNext();) {
                Object entry = it.next();
                if (!entryType.isInstance(entry) || !DUNGEON.equals(structureId.invoke(entry))) continue;
                Object box = bounds.invoke(entry);
                if (minX.getInt(box) == ox && minY.getInt(box) == oy && minZ.getInt(box) == oz
                        && maxX.getInt(box) == ox + 52 && maxY.getInt(box) == oy + 48
                        && maxZ.getInt(box) == oz + 55) return true;
            }
        }
        return false;
    }

    private List<Object> expectedModel() throws ReflectiveOperationException {
        Object template = activeStructure.invoke(structureRegistry, DUNGEON);
        if (!genericType.isInstance(template)) return null;
        if (template == lastTemplate) return model;
        Object blocks = blockCollection.invoke(template);
        List<Object> expected = new ArrayList<>(270);
        int stone = 0;
        for (int dx = 20; dx <= 28; dx++) {
            for (int dy = 14; dy <= 18; dy++) {
                for (int dz = 12; dz <= 17; dz++) {
                    Object authored = templateState.invoke(blocks, blockPos.newInstance(dx, dy, dz));
                    Object display = templateState.invoke(blocks, blockPos.newInstance(dx - 10, dy + 6, dz));
                    if (!authored.equals(display) || (!andesite.equals(authored) && !air.equals(authored))) return null;
                    if (andesite.equals(authored)) stone++;
                    expected.add(authored);
                }
            }
        }
        model = stone == 48 ? expected : null;
        lastTemplate = template;
        return model;
    }

    private boolean plan(Object world, Object point, Object expected, List<Object> repairs)
            throws ReflectiveOperationException {
        Object current = state.invoke(world, point);
        if (expected.equals(current)) return true;
        if (!andesite.equals(expected)) return false;
        Object block = stateBlock.invoke(current);
        if (!"chisel:limestone2".equals(String.valueOf(registryName.invoke(block)))) return false;
        int variant = (int) metadata.invoke(block, current);
        if (variant != 7 && variant != 15) return false;
        repairs.add(point);
        return true;
    }
}
