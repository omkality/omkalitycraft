package net.omkality.terminalkey;

/** Each physical crafting terminal has its own reservation. No block-level sharing. */
public interface BoundPart {
    Reservation omkKey$get();
    void omkKey$set(Reservation value);
}
