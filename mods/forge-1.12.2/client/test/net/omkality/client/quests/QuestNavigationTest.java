package net.omkality.client.quests;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import net.omkality.client.quests.QuestIndex.Entry;
import net.omkality.client.quests.QuestIndex.Selection;

/** JVM controls for localised labels, identity, unavailable links and paging. */
public final class QuestNavigationTest {
    private static int checks;
    private static void check(boolean ok) {
        if (!ok) throw new AssertionError("Quest navigation check " + (checks + 1));
        checks++;
    }

    /** Exercise searches and requirement resolution without loading a game or a player save. */
    public static void main(String[] args) {
        QuestIndex index = new QuestIndex(7);
        Entry horns = new Entry(71, 7, "§cОсторожно! §lРога!§r", "§eГлава 7", false);
        Entry sameTitle = new Entry(81, 8, "Осторожно! Рога!", "Глава 8", false);
        Entry completed = new Entry(82, 8, "Чёрная\nсталь", "Глава 8", true);
        Entry english = new Entry(91, 9, "IRIDIUM", "Chapter 9", false);
        Entry ketchup = new Entry(72, 7, "Вот как делается кетчуп", "Глава 7", false);
        index.add(new Entry(71, 5, "Рога", "Глава 5", false));
        index.add(horns);
        index.add(new Entry(71, 6, "Рога", "Глава 6", false));
        index.add(sameTitle);
        index.add(completed);
        index.add(english);
        index.add(ketchup);
        check(horns.title.equals("Осторожно! Рога!") && horns.chapterTitle.equals("Глава 7"));
        check(index.search(" ").size() == 5);
        check(index.search("кетчуп").equals(Collections.singletonList(ketchup)));
        check(index.search("КЕТчуП как").equals(Collections.singletonList(ketchup)));
        check(index.search("ОСТОРОЖНО рога").equals(Arrays.asList(horns, sameTitle)));
        check(index.search("оГа!").size() == 2);
        check(index.search("Рога кетчуп").isEmpty());
        check(index.search("!!!").isEmpty());
        check(index.search("черная сталь").equals(Collections.singletonList(completed)));
        check(index.search("ЧЁРНАЯ").size() == 1);
        check(index.search("глава").isEmpty());
        Locale before = Locale.getDefault();
        try {
            Locale.setDefault(Locale.forLanguageTag("tr-TR"));
            check(index.search("iridium").equals(Collections.singletonList(english)));
        } finally {
            Locale.setDefault(before);
        }
        check(index.requirements(new int[] {82, 71, 877, 71}, id -> -1).equals(Arrays.asList(horns, completed)));
        check(index.requirements(new int[] {81}, id -> -1).get(0) == sameTitle);
        check(index.requirements(new int[] {877, -1}, id -> -1).isEmpty());
        check(index.requirements(new int[0], id -> -1).isEmpty());
        check(QuestIndex.proxyTarget(477, new int[] {501}, 0, 0) == 501);
        check(QuestIndex.proxyTarget(477, new int[] {501}, 0, 1) == -1);
        check(QuestIndex.proxyTarget(477, new int[] {501}, 1, 0) == -1);
        check(QuestIndex.proxyTarget(477, new int[] {477}, 0, 0) == -1);
        check(QuestIndex.proxyTarget(477, new int[] {501, 502}, 0, 0) == -1);
        check(index.requirements(new int[] {239, 71}, id -> 71).equals(Collections.singletonList(horns)));
        check(index.requirements(new int[] {477}, id -> 82).equals(Collections.singletonList(completed)));
        check(index.requirements(new int[] {477}, id -> 501).isEmpty());
        List<Entry> all = index.search("");
        Selection selection = new Selection(2);
        selection.reset(all);
        check(selection.at(-1) == null && selection.at(2) == null);
        check(selection.at(0) == horns && selection.first() == 0);
        selection.move(1);
        check(selection.at(selection.selected()) == sameTitle && selection.first() == 0);
        selection.scroll(-1);
        check(selection.at(selection.selected()) == sameTitle);
        selection.move(2);
        check(selection.at(selection.selected()) == english && selection.first() == 2);
        selection.scroll(500);
        check(selection.first() == 3 && selection.at(1) == ketchup);
        selection.move(100);
        check(selection.selected() == 1 && selection.first() == 3);
        selection.replace(Arrays.asList(ketchup, horns, completed));
        check(selection.at(selection.selected()) == ketchup && selection.first() == 0);
        selection.replace(Arrays.asList(horns, completed));
        check(selection.at(selection.selected()) == horns);
        selection.replace(Collections.emptyList());
        selection.move(10);
        selection.scroll(9);
        check(selection.selected() == 0 && selection.first() == 0 && selection.at(0) == null);
        check(new Selection(0).rows == 1);
        System.out.println("Quest navigation checks " + checks);
    }
}
