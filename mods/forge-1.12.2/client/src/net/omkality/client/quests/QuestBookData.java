package net.omkality.client.quests;

import betterquesting.api.api.QuestingAPI;
import betterquesting.api.properties.NativeProps;
import betterquesting.api.questing.IQuest;
import betterquesting.api.questing.IQuestLine;
import betterquesting.api2.cache.QuestCache;
import betterquesting.api2.client.gui.controls.PanelButtonQuest;
import betterquesting.api2.storage.DBEntry;
import betterquesting.api2.utils.QuestTranslation;
import betterquesting.questing.QuestDatabase;
import betterquesting.questing.QuestLineDatabase;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import net.minecraft.client.Minecraft;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.util.Tuple;

/** Read the same chapter flags, player visibility and translations as the native quest canvas. */
final class QuestBookData {
    private final List<Tuple<DBEntry<IQuestLine>, Integer>> chapters;

    QuestBookData(List<Tuple<DBEntry<IQuestLine>, Integer>> chapters) { this.chapters = chapters; }

    static DBEntry<?> entry(PanelButtonQuest button) { return (DBEntry<?>)button.getStoredValue(); }
    static IQuest quest(int id) { return (IQuest)QuestDatabase.INSTANCE.getValue(id); }
    static String title(IQuest quest) { return QuestTranslation.translate(quest.getProperty(NativeProps.NAME)); }
    static String logic(IQuest quest) {
        return quest.getProperty(NativeProps.LOGIC_QUEST).toString().toUpperCase(Locale.ROOT);
    }

    private static boolean shown(Tuple<DBEntry<IQuestLine>, Integer> chapter) {
        // Bit 2 is set by refreshChapterVisibility when no quest on the page can be shown.
        return (chapter.func_76340_b() & 4) == 0;
    }

    private static boolean visible(IQuest quest, UUID uuid, EntityPlayer player) {
        return quest != null && QuestCache.isQuestShown(quest, uuid, player);
    }

    QuestIndex index(int current) {
        QuestIndex index = new QuestIndex(current);
        EntityPlayer player = Minecraft.func_71410_x().field_71439_g;
        if (player == null) return index;
        UUID uuid = QuestingAPI.getQuestingUUID(player);
        for (Tuple<DBEntry<IQuestLine>, Integer> chapter : chapters) {
            if (!shown(chapter)) continue;
            DBEntry<IQuestLine> line = chapter.func_76341_a();
            String label = QuestTranslation.translate(line.getValue().getUnlocalisedName());
            for (DBEntry<?> icon : line.getValue().getEntries()) {
                IQuest quest = quest(icon.getID());
                if (visible(quest, uuid, player)) {
                    index.add(new QuestIndex.Entry(icon.getID(), line.getID(), title(quest), label, quest.isComplete(uuid)));
                }
            }
        }
        return index;
    }

    /** DJ2 contains silent, taskless prerequisites with no icon in any chapter.
     * Follow exactly one edge only if both the proxy and its target are visible.
     * Never follow hidden chapters, guess by title or recursively traverse data. */
    static int visibleProxyTarget(int id) {
        IQuest proxy = quest(id);
        EntityPlayer player = Minecraft.func_71410_x().field_71439_g;
        if (player == null || !visible(proxy, QuestingAPI.getQuestingUUID(player), player) ||
                !Boolean.TRUE.equals(proxy.getProperty(NativeProps.SILENT))) return -1;
        int target = QuestIndex.proxyTarget(id, proxy.getRequirements(), proxy.getTasks().size(), proxy.getRewards().size());
        if (target < 0) return -1;
        for (DBEntry<IQuestLine> chapter : QuestLineDatabase.INSTANCE.getEntries()) {
            if (chapter.getValue().getValue(id) != null) return -1;
        }
        return target;
    }

    /** Recheck stale links after progress, party or visibility changes. */
    boolean accessible(int chapterId, int id) {
        EntityPlayer player = Minecraft.func_71410_x().field_71439_g;
        if (player == null) return false;
        for (Tuple<DBEntry<IQuestLine>, Integer> chapter : chapters) {
            DBEntry<IQuestLine> line = chapter.func_76341_a();
            if (line.getID() != chapterId || !shown(chapter)) continue;
            if (id < 0) return true;
            for (DBEntry<?> icon : line.getValue().getEntries()) {
                if (icon.getID() == id) return visible(quest(id), QuestingAPI.getQuestingUUID(player), player);
            }
        }
        return false;
    }
}
