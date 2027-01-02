package net.omkality.client.quests;

import betterquesting.api.questing.IQuest;
import betterquesting.api2.client.gui.misc.IGuiRect;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.function.Consumer;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.FontRenderer;
import net.minecraft.client.gui.GuiTextField;
import net.minecraft.client.resources.I18n;
import net.omkality.client.quests.QuestIndex.Entry;
import net.omkality.client.quests.QuestIndex.Selection;
import static net.minecraft.client.gui.Gui.func_73734_a;

/** A stationary list of links, with vanilla text editing and BQ chapter names. */
final class QuestPicker {
    private static final int ROW = 25;
    private static final int HEADER = 45;
    private static final int FOOTER = 21;
    private final FontRenderer font = Minecraft.func_71410_x().field_71466_p;
    private final Selection items;
    private final IGuiRect book;
    private final int x, y, w, h;
    private final Consumer<Entry> choose;
    private final GuiTextField input;
    private QuestIndex index;
    private final String heading, source;
    private long blink;
    final int sourceId;

    static String label(String ru, String en) {
        return "ru_ru".equals(I18n.func_135052_a("omkalityclient.books.locale")) ? ru : en;
    }

    QuestPicker(IGuiRect book, QuestIndex index, int sourceId, Consumer<Entry> choose) {
        this.book = book;
        this.index = index;
        this.sourceId = sourceId;
        this.choose = choose;
        items = new Selection(Math.min(9, (book.getHeight() - HEADER - FOOTER) / ROW));
        w = Math.min(370, book.getWidth() - 12);
        h = HEADER + items.rows * ROW + FOOTER;
        x = book.getX() + (book.getWidth() - w) / 2;
        y = book.getY() + (book.getHeight() - h) / 2;
        if (sourceId < 0) {
            heading = label("Поиск по названию", "Search by quest name");
            source = null;
            input = new GuiTextField(0, font, x + 10, y + 22, w - 20, 16);
            input.func_146203_f(100);
            input.func_146195_b(true);
            items.reset(index.search(""));
        } else {
            IQuest quest = QuestBookData.quest(sourceId);
            heading = label("Условия", "Requirements") + " (" + QuestBookData.logic(quest) + ")";
            source = QuestIndex.plain(QuestBookData.title(quest));
            input = null;
            items.reset(index.requirements(quest.getRequirements(), QuestBookData::visibleProxyTarget));
        }
    }

    void update(QuestIndex refreshed) {
        index = refreshed;
        items.replace(input == null ? index.requirements(QuestBookData.quest(sourceId).getRequirements(), QuestBookData::visibleProxyTarget)
                : index.search(input.func_146179_b()));
    }

    private int rowAt(int mx, int my) {
        if (mx < x + 6 || mx >= x + w - 6 || my < y + HEADER) return -1;
        int row = (my - y - HEADER) / ROW;
        return items.at(row) == null ? -1 : row;
    }

    private boolean closeAt(int mx, int my) {
        return mx >= x + w - 23 && mx < x + w && my >= y && my < y + 20;
    }

    void click(int mx, int my, int button) {
        if (button != 0) return;
        if (closeAt(mx, my) || mx < x || mx >= x + w || my < y || my >= y + h) {
            choose.accept(null);
            return;
        }
        Entry item = items.at(rowAt(mx, my));
        if (item != null) choose.accept(item);
        else if (input != null && my >= y + 22 && my < y + 38) {
            input.func_146192_a(mx, my, button);
            input.func_146195_b(true);
        }
    }

    void scroll(int amount) { items.scroll(amount); }

    void type(char c, int key) {
        switch (key) {
            case 200: items.move(-1); break;
            case 208: items.move(1); break;
            case 201: items.move(-items.rows); break;
            case 209: items.move(items.rows); break;
            case 28: case 156:
                Entry item = items.at(items.selected());
                if (item != null) choose.accept(item);
                break;
            default:
                if (input != null && input.func_146201_a(c, key)) items.reset(index.search(input.func_146179_b()));
        }
    }

    private void text(String value, int left, int top, int color, int width) {
        if (font.func_78256_a(value) > width) value = font.func_78269_a(value, width - font.func_78256_a("...")) + "...";
        font.func_175063_a(value, left, top, color);
    }

    List<String> tooltip(int mx, int my) {
        Entry entry = items.at(rowAt(mx, my));
        if (entry != null && (font.func_78256_a(entry.title) > w - 45 || font.func_78256_a(entry.chapterTitle) > w - 45))
            return Arrays.asList(entry.title, "§7" + entry.chapterTitle);
        if (source != null && my >= y + 20 && my < y + 40 && mx > x && mx < x + w && font.func_78256_a(source) > w - 20)
            return Collections.singletonList(source);
        return Collections.emptyList();
    }

    void draw(int mx, int my) {
        func_73734_a(book.getX(), book.getY(), book.getX() + book.getWidth(), book.getY() + book.getHeight(), 0x9E061023);
        func_73734_a(x - 1, y - 1, x + w + 1, y + h + 1, 0xFF73879D);
        func_73734_a(x, y, x + w, y + h, 0xFF101927);
        text(heading, x + 10, y + 7, 0xFFF9CC68, w - 34);
        text("X", x + w - 15, y + 7, closeAt(mx, my) ? 0xFFFF887C : 0xFFDFE8ED, 12);
        if (input != null) {
            long tick = System.currentTimeMillis() / 50;
            if (tick != blink) input.func_146178_a();
            blink = tick;
            input.func_146194_f();
        } else text(source, x + 10, y + 26, 0xFFFFFFFF, w - 20);
        int hovered = rowAt(mx, my);
        if (items.count() == 0) {
            text(input == null ? label("Нет видимых условий", "No visible requirements") :
                    label("Квесты не найдены", "No matching quests"), x + 11, y + HEADER + 6, 0xFFA8B7CA, w - 22);
        }
        for (int row = 0; row < items.rows; row++) {
            Entry item = items.at(row);
            if (item == null) break;
            int top = y + HEADER + row * ROW;
            boolean selected = row == items.selected();
            func_73734_a(x + 6, top, x + w - 6, top + ROW - 1,
                    row == hovered ? 0xFF385371 : selected ? 0xFF243E5B : 0xFF192739);
            if (selected) func_73734_a(x + 6, top, x + 8, top + ROW - 1, 0xFF8FD9FA);
            text(item.complete ? "+" : ">", x + 12, top + 8, item.complete ? 0xFF7AED92 : 0xFFF9CC68, 10);
            text(item.title, x + 24, top + 3, 0xFFFFFFFF, w - 45);
            text(item.chapterTitle, x + 24, top + 13, 0xFFABC5DB, w - 45);
        }
        if (items.count() > items.rows) {
            int track = items.rows * ROW - 1;
            int size = Math.max(6, track * items.rows / items.count());
            int top = y + HEADER + (track - size) * items.first() / (items.count() - items.rows);
            func_73734_a(x + w - 5, top, x + w - 2, top + size, 0xFF8FD9FA);
        }
        String count = items.count() == 0 ? "0" : (items.first() + 1) + "-" +
                Math.min(items.count(), items.first() + items.rows) + " / " + items.count();
        int right = x + w - 10 - font.func_78256_a(count);
        text(label("+ выполнен   Enter — перейти   Esc — назад", "+ done   Enter to locate   Esc to close"),
                x + 10, y + h - 14, 0xFFA6BBCE, right - x - 16);
        text(count, right, y + h - 14, 0xFFA6BBCE, w - 20);
    }
}
