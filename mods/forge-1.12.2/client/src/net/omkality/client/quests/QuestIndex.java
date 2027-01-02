package net.omkality.client.quests;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;
import java.util.function.IntUnaryOperator;

/** Screen-local index keyed by BQ ID. Titles are display data, never identities. */
final class QuestIndex {
    private static final Pattern STYLE = Pattern.compile("(?i)§[0-9a-fk-or]");
    private static final Pattern BREAK = Pattern.compile("[^\\p{L}\\p{N}]+");
    private final Map<Integer, Entry> visible = new LinkedHashMap<>();
    private final int current;

    QuestIndex(int current) { this.current = current; }

    static String plain(String label) {
        return STYLE.matcher(label).replaceAll("").replace('\n', ' ').replace('\r', ' ').trim();
    }

    private static String key(String label) {
        return BREAK.matcher(plain(label).toLowerCase(Locale.ROOT).replace('ё', 'е')).replaceAll(" ").trim();
    }

    static final class Entry {
        final int id, chapter;
        final String title, chapterTitle, key;
        final boolean complete;

        Entry(int id, int chapter, String title, String chapterTitle, boolean complete) {
            this.id = id;
            this.chapter = chapter;
            this.title = plain(title);
            this.chapterTitle = plain(chapterTitle);
            this.key = key(title);
            this.complete = complete;
        }
    }

    void add(Entry entry) {
        if (entry.chapter == current || !visible.containsKey(entry.id)) visible.put(entry.id, entry);
    }

    List<Entry> search(String text) {
        String query = key(text);
        List<Entry> matches = new ArrayList<>();
        if (query.isEmpty()) {
            if (plain(text).isEmpty()) matches.addAll(visible.values());
            return matches;
        }
        String[] parts = query.split(" ");
        entries: for (Entry entry : visible.values()) {
            for (String part : parts) {
                if (!entry.key.contains(part)) continue entries;
            }
            matches.add(entry);
        }
        matches.sort(Comparator.comparingInt(e -> e.key.equals(query) ? 0 : e.key.startsWith(query) ? 1 : 2));
        return matches;
    }

    static int proxyTarget(int id, int[] links, int tasks, int rewards) {
        return links.length == 1 && links[0] != id && tasks == 0 && rewards == 0 ? links[0] : -1;
    }

    List<Entry> requirements(int[] ids, IntUnaryOperator proxy) {
        List<Entry> matches = new ArrayList<>();
        for (int id : ids) {
            Entry entry = visible.get(id);
            if (entry == null) entry = visible.get(proxy.applyAsInt(id));
            if (entry != null && !matches.contains(entry)) matches.add(entry);
        }
        Collections.sort(matches, Comparator.comparing(e -> e.complete));
        return matches;
    }

    /** The keyboard selection always stays within the visible page. */
    static final class Selection {
        final int rows;
        private List<Entry> entries = Collections.emptyList();
        private int index, first;

        Selection(int rows) { this.rows = Math.max(1, rows); }

        void reset(List<Entry> matches) {
            entries = matches;
            index = first = 0;
        }

        void replace(List<Entry> matches) {
            Entry previous = at(selected());
            entries = matches;
            if (previous != null) {
                for (int i = 0; i < entries.size(); i++) {
                    if (entries.get(i).id == previous.id) {
                        index = i;
                        scroll(0);
                        move(i - index);
                        return;
                    }
                }
            }
            reset(matches);
        }

        void move(int delta) {
            index = Math.max(0, Math.min(entries.size() - 1, index + delta));
            first = Math.max(index - rows + 1, Math.min(index, first));
        }

        void scroll(int delta) {
            first = Math.max(0, Math.min(entries.size() - rows, first + delta));
            index = Math.max(first, Math.min(index, first + rows - 1));
        }

        int count() { return entries.size(); }
        int first() { return first; }
        int selected() { return index - first; }

        Entry at(int row) {
            return row < 0 || row >= rows || row + first >= count() ? null : entries.get(row + first);
        }
    }
}
