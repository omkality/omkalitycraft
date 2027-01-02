package net.omkality.client.quests;

import betterquesting.api.questing.IQuest;
import betterquesting.api.questing.IQuestLine;
import betterquesting.api2.client.gui.controls.PanelButton;
import betterquesting.api2.client.gui.controls.PanelButtonQuest;
import betterquesting.api2.client.gui.misc.GuiRectangle;
import betterquesting.api2.client.gui.misc.IGuiRect;
import betterquesting.api2.client.gui.panels.lists.CanvasQuestLine;
import betterquesting.api2.storage.DBEntry;
import betterquesting.storage.QuestSettings;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Deque;
import java.util.List;
import net.minecraft.client.Minecraft;
import net.minecraft.util.Tuple;
import org.lwjgl.input.Keyboard;
import static net.minecraft.client.gui.Gui.func_73734_a;
import static net.omkality.client.quests.QuestPicker.label;

/** A player-only navigation panel scoped to one chapter screen and one local quest database. */
public final class QuestNavigation extends PanelButton {
    /** Use Better Questing's own refresh routine for all changes of chapter. */
    public interface Book {
        /** Return the selected chapter ID, or -1 before the first selection. */
        int omkality$chapter();
        /** Select a validated, visible chapter and rebuild the native canvas. */
        void omkality$selectChapter(int id);
    }

    private static final class View {
        final int chapter, id, x, y;
        final float zoom;
        View(int chapter, int id, CanvasQuestLine canvas) {
            this.chapter = chapter;
            this.id = id;
            x = canvas.getScrollX();
            y = canvas.getScrollY();
            zoom = canvas.getZoom();
        }
    }

    private final Book book;
    private final IGuiRect page;
    private final CanvasQuestLine canvas;
    private final QuestBookData data;
    private final Deque<View> history = new ArrayDeque<>();
    private final PanelButton back;
    private QuestPicker picker;
    private PanelButtonQuest focus;
    private int focusedId = -1;
    private int focusedChapter = -1;

    /** Keep controls in the reserved top margin, outside both versions of the chapter header. */
    public QuestNavigation(Book book, IGuiRect page, CanvasQuestLine canvas,
            List<Tuple<DBEntry<IQuestLine>, Integer>> chapters) {
        super(new GuiRectangle(page.getWidth() - 66, -15, 62, 14, -5), -1, label("Поиск", "Search"));
        this.book = book;
        this.page = page;
        this.canvas = canvas;
        data = new QuestBookData(chapters);
        back = new PanelButton(new GuiRectangle(page.getX() + page.getWidth() - 130, page.getY() - 15, 62, 14, -5),
                -1, label("Назад", "Go back")) {
            @Override public void onButtonClick() { restore(); }
        };
    }

    @Override public void onButtonClick() { show(-1); }

    private void show(int source) {
        picker = new QuestPicker(page, data.index(book.omkality$chapter()), source, this::jump);
    }

    /** Consume Escape only in a stationary picker. */
    public boolean dismiss() {
        if (picker == null) return false;
        picker = null;
        return true;
    }

    /** Drop hidden or stale results on a native party or progression update. */
    public void refresh() {
        if (picker != null) {
            int chapter = book.omkality$chapter();
            if (picker.sourceId >= 0 && !data.accessible(chapter, picker.sourceId)) dismiss();
            else picker.update(data.index(chapter));
        }
        focus = book.omkality$chapter() == focusedChapter ? find(focusedId) : null;
    }

    private PanelButtonQuest find(int id) {
        if (id < 0) return null;
        for (PanelButtonQuest node : canvas.getQuestButtons()) {
            if (QuestBookData.entry(node).getID() == id) return node;
        }
        return null;
    }

    private void mark(int id) {
        focus = find(id);
        focusedId = focus == null ? -1 : id;
        focusedChapter = book.omkality$chapter();
    }

    private void jump(QuestIndex.Entry target) {
        int source = picker.sourceId;
        dismiss();
        if (target == null || !data.accessible(target.chapter, target.id)) return;
        int previous = book.omkality$chapter();
        if (previous >= 0) {
            if (history.size() >= 16) history.removeLast();
            int origin = source >= 0 ? source : previous == focusedChapter ? focusedId : -1;
            history.push(new View(previous, origin, canvas));
        }
        if (target.chapter != previous) book.omkality$selectChapter(target.chapter);
        mark(target.id);
        if (focus == null) return;
        GuiRectangle icon = focus.rect;
        IGuiRect bounds = canvas.getTransform();
        canvas.setZoom(Math.max(1.25f, canvas.getZoom()));
        float zoom = canvas.getZoom();
        canvas.setScrollX(icon.getX() + icon.getWidth() / 2 - Math.round(bounds.getWidth() / (2 * zoom)));
        canvas.setScrollY(icon.getY() + icon.getHeight() / 2 - Math.round(bounds.getHeight() / (2 * zoom)));
        canvas.updatePanelScroll();
    }

    private void restore() {
        while (!history.isEmpty()) {
            View view = history.pop();
            if (!data.accessible(view.chapter, view.id)) continue;
            if (view.chapter != book.omkality$chapter()) book.omkality$selectChapter(view.chapter);
            canvas.setZoom(view.zoom);
            canvas.setScrollX(view.x);
            canvas.setScrollY(view.y);
            canvas.updatePanelScroll();
            mark(view.id);
            return;
        }
    }

    private void highlight() {
        if (focus == null || book.omkality$chapter() != focusedChapter) return;
        IGuiRect bounds = canvas.getTransform();
        float zoom = canvas.getZoom();
        int x = bounds.getX() + Math.round((focus.rect.getX() - canvas.getScrollX()) * zoom) - 2;
        int y = bounds.getY() + Math.round((focus.rect.getY() - canvas.getScrollY()) * zoom) - 2;
        int right = x + Math.round(focus.rect.getWidth() * zoom) + 4;
        int bottom = y + Math.round(focus.rect.getHeight() * zoom) + 4;
        if (!bounds.contains(x, y) || !bounds.contains(right - 1, bottom - 1)) return;
        int gold = 0xFFFFCF5A;
        func_73734_a(x, y, right, y + 2, gold);
        func_73734_a(x, bottom - 2, right, bottom, gold);
        func_73734_a(x, y, x + 2, bottom, gold);
        func_73734_a(right - 2, y, right, bottom, gold);
    }

    @Override public void drawPanel(int x, int y, float ticks) {
        super.drawPanel(x, y, ticks);
        if (!history.isEmpty()) back.drawPanel(x, y, ticks);
        highlight();
        if (picker != null) picker.draw(x, y);
    }

    private PanelButtonQuest linked(int x, int y) {
        if (!canvas.getTransform().contains(x, y)) return null;
        PanelButtonQuest button = canvas.getButtonAt(x, y);
        if (button == null || !button.isEnabled() || QuestBookData.entry(button) == null) return null;
        if (QuestSettings.INSTANCE.canUserEdit(Minecraft.func_71410_x().field_71439_g)) return null;
        IQuest quest = (IQuest)QuestBookData.entry(button).getValue();
        return quest.getRequirements().length == 0 ? null : button;
    }

    @Override public boolean onMouseClick(int x, int y, int button) {
        if (picker != null) {
            picker.click(x, y, button);
            return true;
        }
        if (super.onMouseClick(x, y, button)) return true;
        if (!history.isEmpty() && back.onMouseClick(x, y, button)) return true;
        PanelButtonQuest node = linked(x, y);
        if (node == null || (button != 1 && (button != 0 || node.isActive()))) return false;
        show(QuestBookData.entry(node).getID());
        return true;
    }

    @Override public boolean onMouseRelease(int x, int y, int button) {
        return picker != null || super.onMouseRelease(x, y, button) ||
                (!history.isEmpty() && back.onMouseRelease(x, y, button));
    }

    @Override public boolean onMouseScroll(int x, int y, int scroll) {
        if (picker == null) return false;
        picker.scroll(scroll);
        return true;
    }

    @Override public boolean onKeyTyped(char c, int key) {
        if (picker != null) {
            picker.type(c, key);
            return true;
        }
        if (key == 33 && (Keyboard.isKeyDown(29) || Keyboard.isKeyDown(157) ||
                Keyboard.isKeyDown(219) || Keyboard.isKeyDown(220))) {
            show(-1);
            return true;
        }
        return false;
    }

    @Override public List<String> getTooltip(int x, int y) {
        if (picker != null) return picker.tooltip(x, y);
        if (getTransform().contains(x, y))
            return Collections.singletonList(label("Поиск по названию", "Search by quest name") + " (Ctrl+F)");
        if (!history.isEmpty() && back.getTransform().contains(x, y))
            return Collections.singletonList(label("Вернуться к предыдущему виду", "Return to the previous view"));
        PanelButtonQuest node = linked(x, y);
        if (node == null) return null;
        List<String> nativeTooltip = canvas.getTooltip(x, y);
        if (nativeTooltip == null) return null;
        List<String> result = new ArrayList<>(nativeTooltip);
        result.add("§b" + label("ПКМ — перейти к условиям", "Right-click to view requirements"));
        return result;
    }
}
