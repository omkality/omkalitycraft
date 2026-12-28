package net.omkality.terminalkey;

import java.util.UUID;

/** A UUID, never a nickname or a transferable key, authorizes access. */
public final class Reservation {
    public final UUID owner;
    public final String name;
    public final short team;

    public Reservation(UUID owner, String name, short team) {
        if (owner == null || !validName(name)) throw new IllegalArgumentException("Invalid binding");
        this.owner = owner;
        this.name = name;
        this.team = team;
    }

    public static boolean validName(String name) {
        return name != null && name.matches("[a-zA-Z0-9_]{1,16}");
    }

    public enum Action {
        OPEN, OCCUPIED, DENIED, BIND, RELEASE, UNBOUND, ALREADY_MINE, BUSY
    }

    /** A team owner may explicitly free an abandoned bench, never open it as its user. */
    public static Action decide(Reservation current, UUID actor, boolean member,
                                boolean teamOwner, boolean key, boolean sneak, boolean busy) {
        boolean mine = current != null && current.owner.equals(actor);
        if (!key) return current == null || (member && mine) ? Action.OPEN : Action.OCCUPIED;
        if (!member) return Action.DENIED;
        if (sneak) {
            if (current == null) return Action.UNBOUND;
            return (mine || teamOwner) ? Action.RELEASE : Action.OCCUPIED;
        }
        if (current != null) return mine ? Action.ALREADY_MINE : Action.OCCUPIED;
        return busy ? Action.BUSY : Action.BIND;
    }
}
