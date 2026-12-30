package net.omkality.patches;

import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.util.ArrayDeque;
import java.util.HashSet;
import java.util.Set;

/** Derive a stable search origin from the connected interior of an active frame. */
final class PortalFrame {
    private static final int MAX_SIDE = 21;
    private static final int[][] ADJACENT = {
        {-1, 0, 0}, {1, 0, 0}, {0, -1, 0}, {0, 1, 0}, {0, 0, -1}, {0, 0, 1}
    };
    private static Constructor<?> position;
    private static Method loaded, state, block, name;

    static void install(Class<?> world, Class<?> blockPos) throws ReflectiveOperationException {
        Class<?> blockType = Class.forName("net.minecraft.block.Block");
        position = blockPos.getConstructor(int.class, int.class, int.class);
        loaded = world.getMethod("func_175667_e", blockPos);
        state = world.getMethod("func_180495_p", blockPos);
        block = Class.forName("net.minecraft.block.state.IBlockState").getMethod("func_177230_c");
        name = blockType.getMethod("getRegistryName");
    }

    static String registryName(Object block) throws ReflectiveOperationException {
        return String.valueOf(name.invoke(block));
    }

    private static Object blockAt(Object world, int x, int y, int z) throws ReflectiveOperationException {
        if (y < 0 || y > 255) return null;
        Object point = position.newInstance(x, y, z);
        return (boolean) loaded.invoke(world, point) ? block.invoke(state.invoke(world, point)) : null;
    }

    static double[] center(Object world, String portal, double x, double y, double z,
                           float width, float height, boolean horizontal) throws ReflectiveOperationException {
        for (int px = floor(x - width / 2); px <= floor(x + width / 2); px++) {
            for (int py = floor(y); py <= floor(y + height); py++) {
                for (int pz = floor(z - width / 2); pz <= floor(z + width / 2); pz++) {
                    Object owner = blockAt(world, px, py, pz);
                    if (owner != null && portal.equals(registryName(owner))) {
                        return rectangle(world, owner, new Point(px, py, pz), horizontal);
                    }
                }
            }
        }
        return null;
    }

    /** A native exit may be beside the frame or just above a horizontal pool. */
    static double[] nearest(Object world, String portal, double x, double y, double z, boolean horizontal)
            throws ReflectiveOperationException {
        double closest = 16.0;
        Point candidate = null;
        Object owner = null;
        for (int ix = floor(x) - 3; ix <= floor(x) + 3; ix++) {
            for (int iy = floor(y) - 3; iy <= floor(y) + 3; iy++) {
                for (int iz = floor(z) - 3; iz <= floor(z) + 3; iz++) {
                    double dx = ix + .5 - x, dy = iy + .5 - y, dz = iz + .5 - z;
                    double distance = dx * dx + dy * dy + dz * dz;
                    if (distance >= closest) continue;
                    Object found = blockAt(world, ix, iy, iz);
                    if (found != null && portal.equals(registryName(found))) {
                        closest = distance;
                        candidate = new Point(ix, iy, iz);
                        owner = found;
                    }
                }
            }
        }
        return candidate == null ? null : rectangle(world, owner, candidate, horizontal);
    }

    /** The caller checks world bounds before reading the previously visited center. */
    static boolean active(Object world, String portal, double[] point) throws ReflectiveOperationException {
        Object pos = position.newInstance(floor(point[0]), floor(point[1]), floor(point[2]));
        return portal.equals(registryName(block.invoke(state.invoke(world, pos))));
    }

    private static double[] rectangle(Object world, Object portal, Point first,
                                      boolean horizontal) throws ReflectiveOperationException {
        Set<Point> seen = new HashSet<>();
        ArrayDeque<Point> queue = new ArrayDeque<>();
        seen.add(first);
        queue.add(first);
        int minX = first.x, minY = first.y, minZ = first.z;
        int maxX = first.x, maxY = first.y, maxZ = first.z;
        while (!queue.isEmpty()) {
            Point point = queue.removeFirst();
            minX = Math.min(minX, point.x);
            minY = Math.min(minY, point.y);
            minZ = Math.min(minZ, point.z);
            maxX = Math.max(maxX, point.x);
            maxY = Math.max(maxY, point.y);
            maxZ = Math.max(maxZ, point.z);
            if (maxX - minX >= MAX_SIDE || maxY - minY >= MAX_SIDE || maxZ - minZ >= MAX_SIDE
                    || (horizontal ? minY != maxY : minX != maxX && minZ != maxZ)) {
                return null;
            }
            for (int[] direction : ADJACENT) {
                Point next = new Point(point.x + direction[0], point.y + direction[1], point.z + direction[2]);
                if (!seen.contains(next) && blockAt(world, next.x, next.y, next.z) == portal) {
                    seen.add(next);
                    queue.add(next);
                }
            }
        }
        int cells = (maxX - minX + 1) * (maxY - minY + 1) * (maxZ - minZ + 1);
        if (cells != seen.size() || cells < 4) return null;
        return new double[] {(minX + maxX + 1) / 2.0, minY, (minZ + maxZ + 1) / 2.0};
    }

    private static int floor(double position) {
        return (int) Math.floor(position);
    }

    private static final class Point {
        final int x, y, z;

        Point(int x, int y, int z) {
            this.x = x;
            this.y = y;
            this.z = z;
        }

        @Override public boolean equals(Object value) {
            if (!(value instanceof Point)) return false;
            Point other = (Point) value;
            return x == other.x && y == other.y && z == other.z;
        }

        @Override public int hashCode() {
            return (31 * x + y) * 31 + z;
        }
    }

    private PortalFrame() {}
}
