package net.omkality.patches;

/** Reversible mapping for frame portals between unequal finite borders. */
final class PortalScale {
    private PortalScale() {}

    /**
     * Preserve the exact dimension ratio over the inner 75%. Compress the outer quarter
     * only in the smaller world to leave room for a native search and frame construction.
     * Apply the inverse before searching in the larger world.
     */
    static double convert(double coordinate, double low, double high, double destLow, double destHigh) {
        double radius = (high - low) / 2.0, destination = (destHigh - destLow) / 2.0;
        if (!(radius > 0 && destination > 0) || radius == destination) return coordinate;
        double offset = coordinate - (low + radius);
        double normalized = Math.min(1.0, Math.abs(offset) / radius);
        double reserve = Math.min(0.125, 320.0 / Math.min(radius, destination));
        if (normalized > 0.75) {
            double factor = 1.0 - 4.0 * reserve;
            if (radius < destination) factor = 1.0 / factor;
            normalized = Math.min(1.0, 0.75 + (normalized - 0.75) * factor);
        }
        return destLow + destination + Math.copySign(normalized * destination, offset);
    }
}
