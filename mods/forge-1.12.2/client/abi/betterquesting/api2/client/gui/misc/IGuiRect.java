package betterquesting.api2.client.gui.misc;

/** Compile-only Better Questing signature. */
public interface IGuiRect {
    int getX();
    int getY();
    int getWidth();
    int getHeight();
    boolean contains(int x, int y);
}
