package betterquesting.api2.client.gui.panels.lists;

import betterquesting.api2.client.gui.controls.PanelButtonQuest;
import betterquesting.api2.client.gui.misc.IGuiRect;
import java.util.Collection;
import java.util.List;

/** Compile-only Better Questing signature. */
public class CanvasQuestLine {
    public Collection<PanelButtonQuest> getQuestButtons() { throw new UnsupportedOperationException(); }
    public PanelButtonQuest getButtonAt(int x, int y) { throw new UnsupportedOperationException(); }
    public IGuiRect getTransform() { throw new UnsupportedOperationException(); }
    public int getScrollX() { throw new UnsupportedOperationException(); }
    public int getScrollY() { throw new UnsupportedOperationException(); }
    public float getZoom() { throw new UnsupportedOperationException(); }
    public void setScrollX(int x) { throw new UnsupportedOperationException(); }
    public void setScrollY(int y) { throw new UnsupportedOperationException(); }
    public void setZoom(float zoom) { throw new UnsupportedOperationException(); }
    public void updatePanelScroll() { throw new UnsupportedOperationException(); }
    public List<String> getTooltip(int x, int y) { throw new UnsupportedOperationException(); }
}
