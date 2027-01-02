package betterquesting.api2.client.gui.controls;

import betterquesting.api2.client.gui.misc.IGuiRect;
import betterquesting.api2.client.gui.panels.IGuiPanel;
import java.util.List;

/** Compile-only Better Questing signature. */
public class PanelButton implements IGuiPanel {
    public PanelButton(IGuiRect rect, int id, String text) { throw new UnsupportedOperationException(); }
    public boolean isActive() { throw new UnsupportedOperationException(); }
    public boolean isEnabled() { throw new UnsupportedOperationException(); }
    public IGuiRect getTransform() { throw new UnsupportedOperationException(); }
    public void drawPanel(int x, int y, float ticks) { throw new UnsupportedOperationException(); }
    public boolean onMouseClick(int x, int y, int click) { throw new UnsupportedOperationException(); }
    public boolean onMouseRelease(int x, int y, int click) { throw new UnsupportedOperationException(); }
    public boolean onMouseScroll(int x, int y, int scroll) { throw new UnsupportedOperationException(); }
    public boolean onKeyTyped(char c, int key) { throw new UnsupportedOperationException(); }
    public List<String> getTooltip(int x, int y) { throw new UnsupportedOperationException(); }
    public void onButtonClick() { throw new UnsupportedOperationException(); }
}
