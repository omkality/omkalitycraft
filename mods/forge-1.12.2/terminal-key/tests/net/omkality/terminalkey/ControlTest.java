package net.omkality.terminalkey;

import java.util.UUID;
import static net.omkality.terminalkey.Reservation.Action.*;
import static net.omkality.terminalkey.Reservation.decide;

/** Standalone assertions. This class must never be present in the mod jar. */
public final class ControlTest {
    public static void main(String[] args) {
        if (!ControlTest.class.desiredAssertionStatus()) {
            throw new IllegalStateException("Run the terminal key controls with -ea");
        }
        UUID owner = new UUID(0, 1);
        UUID member = new UUID(0, 2);
        UUID leader = new UUID(0, 3);
        Reservation east = new Reservation(owner, "Owner", (short) 42);
        Reservation west = new Reservation(member, "Member", (short) 42);

        assert decide(null, owner, true, false, true, false, false) == BIND;
        assert decide(null, owner, true, false, true, true, false) == UNBOUND;
        assert decide(null, owner, true, false, true, false, true) == BUSY;
        assert decide(east, owner, true, false, true, false, false) == ALREADY_MINE;
        assert decide(east, owner, true, false, true, true, false) == RELEASE;
        assert decide(east, owner, true, false, false, false, false) == OPEN;
        assert decide(east, owner, false, false, false, false, false) == OCCUPIED;
        assert decide(east, owner, false, false, true, true, false) == DENIED;
        assert decide(west, owner, true, false, false, false, false) == OCCUPIED;
        assert decide(west, member, true, false, false, false, false) == OPEN;
        assert decide(east, member, true, false, true, false, false) == OCCUPIED;
        assert decide(east, member, true, false, true, true, false) == OCCUPIED;
        assert decide(east, leader, true, true, true, false, false) == OCCUPIED;
        assert decide(east, leader, true, true, false, false, false) == OCCUPIED;
        assert decide(east, leader, true, true, true, true, false) == RELEASE;
        // A familiar name is not an account identifier.
        assert decide(new Reservation(member, "Owner", (short) 42), owner,
            true, false, false, false, false) == OCCUPIED;
        for (boolean sneak : new boolean[]{true, false}) {
            assert decide(null, owner, false, false, false, sneak, false) == OPEN;
            assert decide(null, owner, false, false, true, sneak, false) == DENIED;
            assert decide(east, owner, false, false, true, sneak, false) == DENIED;
            assert decide(east, member, false, false, false, sneak, false) == OCCUPIED;
        }
        assert Reservation.validName("X12345678901234_");
        for (String invalid : new String[]{null, "", "a\nb", "§cOwner", "XX123456789012345"}) {
            assert !Reservation.validName(invalid);
        }
        System.out.println("Terminal key access controls passed");
    }
}
