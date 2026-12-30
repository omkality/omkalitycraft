package net.omkality.patches;

/** For each block, a round trip must invert the projection even at the edge of a shifted border. */
public final class PortalScaleControlsTest {
    private static void close(double observed, double expected) {
        if (!(Math.abs(observed - expected) < 1E-7)) throw new AssertionError(observed + " != " + expected);
    }

    private static void check(int a, int b, int radius, int smaller) {
        double last = Double.NEGATIVE_INFINITY;
        for (int i = -2 * radius; i <= 2 * radius; i++) {
            double x = a + i / 2.0;
            double y = PortalScale.convert(x, a - radius, a + radius, b - smaller, b + smaller);
            if (!(y > last)) throw new AssertionError("Overlapping search centers");
            last = y;
            if (Math.abs(i) <= 1.5 * radius) close(y, b + (x - a) * smaller / radius);
            close(PortalScale.convert(y, b - smaller, b + smaller, a - radius, a + radius), x);
        }
        close(last, b + smaller - Math.min(320, smaller / 8.0));
    }

    /** Exercise both directions, the unchanged equal-size case, and the saturated fringe. */
    public static void main(String[] args) {
        check(0, 0, 16384, 4096);
        check(-120, 970, 4969, 800);
        close(PortalScale.convert(-10200, -16384, 16384, -4096, 4096), -2550);
        close(PortalScale.convert(-4000, -4096, 4096, -4096, 4096), -4000);
        close(PortalScale.convert(4096, -4096, 4096, -16384, 16384), 16384);
        close(PortalScale.convert(90, 0, 0, -100, 100), 90);
        System.out.println("DJ2 portal coordinate controls passed");
    }
}
