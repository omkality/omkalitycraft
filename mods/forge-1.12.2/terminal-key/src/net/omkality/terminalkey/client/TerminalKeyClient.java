package net.omkality.terminalkey.client;

import java.util.ArrayList;
import java.util.List;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.FontRenderer;
import net.minecraft.client.renderer.GlStateManager;
import net.minecraft.client.renderer.block.model.ModelResourceLocation;
import net.minecraft.entity.Entity;
import net.minecraft.util.EnumFacing;
import net.minecraft.util.math.BlockPos;
import net.minecraftforge.client.event.ModelRegistryEvent;
import net.minecraftforge.client.event.RenderWorldLastEvent;
import net.minecraftforge.client.model.ModelLoader;
import net.minecraftforge.event.world.WorldEvent;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.relauncher.Side;
import net.omkality.terminalkey.TerminalKey;
import org.lwjgl.opengl.GL11;

/** Client-only model registration and physical labels on the bound AE2 faces. */
@Mod.EventBusSubscriber(modid = "omkterminalkey", value = Side.CLIENT)
public final class TerminalKeyClient {
    private static final List<Badge> NEARBY = new ArrayList<>();
    private static final double MAX_DISTANCE = 12.0;

    private TerminalKeyClient() {}

    private static final class Badge {
        final int dimension;
        final BlockPos pos;
        final EnumFacing face;
        final String owner;

        Badge(int dimension, BlockPos pos, EnumFacing face, String owner) {
            this.dimension = dimension;
            this.pos = pos;
            this.face = face;
            this.owner = owner;
        }
    }

    /** Use the bundled item model for the single, reusable key. */
    @SubscribeEvent
    public static void registerModel(ModelRegistryEvent event) {
        ModelLoader.setCustomModelResourceLocation(TerminalKey.KEY, 0,
            new ModelResourceLocation("omkterminalkey:terminal_key", "inventory"));
    }

    /** Begin a replacement snapshot on the main client thread. */
    public static void clear() {
        NEARBY.clear();
    }

    /** Append one visible terminal face from the server's nearby snapshot. */
    public static void update(int dimension, BlockPos pos, EnumFacing face, String ownerName) {
        if (!ownerName.isEmpty()) {
            NEARBY.add(new Badge(dimension, pos, face, ownerName));
        }
    }

    /** Never carry the previous world's names into a new connection. */
    @SubscribeEvent
    public static void unload(WorldEvent.Unload event) {
        if (event.getWorld().field_72995_K) {
            clear();
        }
    }

    /** Keep the world's depth buffer so neither walls nor machines reveal names. */
    @SubscribeEvent
    public static void render(RenderWorldLastEvent event) {
        if (NEARBY.isEmpty()) return;
        Minecraft game = Minecraft.func_71410_x();
        Entity view = game.func_175606_aa();
        if (view == null || game.field_71441_e == null) return;
        float t = event.getPartialTicks();
        double x = view.field_70142_S + (view.field_70165_t - view.field_70142_S) * t;
        double y = view.field_70137_T + (view.field_70163_u - view.field_70137_T) * t;
        double z = view.field_70136_U + (view.field_70161_v - view.field_70136_U) * t;
        for (Badge badge : NEARBY) {
            if (badge.dimension != view.field_71093_bK) continue;
            double dx = badge.pos.func_177958_n() + 0.5 - x;
            double dy = badge.pos.func_177956_o() + 0.5 - y;
            double dz = badge.pos.func_177952_p() + 0.5 - z;
            double eyeY = dy - view.func_70047_e();
            if (dx * dx + eyeY * eyeY + dz * dz > MAX_DISTANCE * MAX_DISTANCE) continue;
            EnumFacing face = badge.face;
            double dot = dx * face.func_82601_c() + eyeY * face.func_96559_d()
                + dz * face.func_82599_e();
            if (dot >= -0.5 || !game.field_71441_e.func_175667_e(badge.pos)
                || game.field_71441_e.func_175625_s(badge.pos) == null) continue;
            draw(game.field_71466_p, badge, dx, dy, dz);
        }
    }

    private static void draw(FontRenderer font, Badge badge, double x, double y, double z) {
        // The AE2 display occupies the inner 12/16 of a block face. Keep the
        // lower bezel clear of the crafting symbol, including for long names.
        int width = font.func_78256_a(badge.owner) + 20;
        double scale = Math.min(0.0105, 0.68 / width);
        int texture = GL11.glGetInteger(GL11.GL_TEXTURE_BINDING_2D);
        boolean alpha = GL11.glIsEnabled(GL11.GL_ALPHA_TEST);
        GL11.glPushMatrix();
        GL11.glPushAttrib(GL11.GL_ENABLE_BIT | GL11.GL_CURRENT_BIT
            | GL11.GL_DEPTH_BUFFER_BIT | GL11.GL_COLOR_BUFFER_BIT);
        try {
            GL11.glTranslated(x, y, z);
            switch (badge.face) {
                case NORTH: GL11.glRotatef(180, 0, 1, 0); break;
                case WEST:  GL11.glRotatef(-90, 0, 1, 0); break;
                case EAST:  GL11.glRotatef(90, 0, 1, 0); break;
                case UP:    GL11.glRotatef(-90, 1, 0, 0); break;
                case DOWN:  GL11.glRotatef(90, 1, 0, 0); break;
                default: break; // South already faces +Z.
            }
            GL11.glTranslated(0, -0.265, 0.503);
            GL11.glScaled(scale, -scale, scale);
            GL11.glTranslated(-width / 2.0, -8, 0);
            GL11.glEnable(GL11.GL_DEPTH_TEST);
            GL11.glDepthMask(false);
            GL11.glDisable(GL11.GL_LIGHTING);
            GL11.glDisable(GL11.GL_CULL_FACE);
            GL11.glDisable(GL11.GL_TEXTURE_2D);
            GL11.glBegin(GL11.GL_QUADS);
            rect(1, 0, width - 1, 16, 0x08131f);
            rect(0, 1, width, 15, 0x08131f);
            rect(1, 1, width - 1, 2, 0x428c98);
            rect(1, 14, width - 1, 15, 0x18445a);
            // A miniature brass key with a cyan inset, matching the inventory icon.
            rect(3, 5, 9, 11, 0xffc258);
            rect(5, 7, 7, 9, 0x52e6f4);
            rect(9, 7, 14, 9, 0xffc258);
            rect(12, 9, 14, 11, 0xffc258);
            GL11.glEnd();
            GL11.glEnable(GL11.GL_TEXTURE_2D);
            font.func_78276_b(badge.owner, 16, 4, 0xffecffff);
        } finally {
            // FontRenderer uses Minecraft's texture, alpha and colour caches.
            GlStateManager.func_179144_i(texture);
            if (!alpha) GlStateManager.func_179118_c();
            GlStateManager.func_179117_G();
            GL11.glPopAttrib();
            GL11.glPopMatrix();
        }
    }

    private static void rect(int left, int top, int right, int bottom, int rgb) {
        GL11.glColor3ub((byte) (rgb >>> 16), (byte) (rgb >>> 8), (byte) rgb);
        GL11.glVertex2i(left, top);
        GL11.glVertex2i(left, bottom);
        GL11.glVertex2i(right, bottom);
        GL11.glVertex2i(right, top);
    }
}
