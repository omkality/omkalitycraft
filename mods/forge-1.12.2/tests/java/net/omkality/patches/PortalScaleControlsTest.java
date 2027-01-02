package net.omkality.patches;

/** Portal projection and the movement snapshot restored by the enclosing network tick. */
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

    private static final class Traveler {
        public Handler field_71135_a;
        double z;
    }

    private static final class Handler {
        public Traveler field_147369_b;
        double first, last;
        private void func_184342_d() { first = last = field_147369_b.z; }
    }

    private static void movement() throws ReflectiveOperationException {
        PortalReturn.NetherMovement sync = new PortalReturn.NetherMovement(Traveler.class);
        Traveler actor = new Traveler();
        sync.arrived(actor, "minecraft:portal");
        Handler handler = new Handler();
        actor.field_71135_a = handler;
        handler.field_147369_b = actor;
        actor.z = -10151.5;
        handler.func_184342_d();
        actor.z = -1268.5;
        sync.arrived(actor, "divinerpg:eden_portal");
        close(handler.first, -10151.5);
        sync.arrived(actor, "minecraft:portal");
        close(handler.first, actor.z);
        close(handler.last, actor.z);
        handler.field_147369_b = new Traveler();
        sync.arrived(actor, "minecraft:portal");
        close(handler.first, -1268.5);
    }

    /** Exercise projection, unchanged equal-size worlds and a transfer within a player tick. */
    public static void main(String[] args) throws ReflectiveOperationException {
        movement();
        check(0, 0, 16384, 4096);
        check(-120, 970, 4969, 800);
        close(PortalScale.convert(-10200, -16384, 16384, -4096, 4096), -2550);
        close(PortalScale.convert(-4000, -4096, 4096, -4096, 4096), -4000);
        close(PortalScale.convert(4096, -4096, 4096, -16384, 16384), 16384);
        close(PortalScale.convert(90, 0, 0, -100, 100), 90);
        System.out.println("DJ2 portal coordinate controls passed");
    }
}
