package betterquesting.questing;

import betterquesting.api.questing.IQuestLine;
import betterquesting.api2.storage.DBEntry;
import java.util.List;

/** Compile-only Better Questing signature. */
public class QuestLineDatabase {
    public static QuestLineDatabase INSTANCE;
    public List<DBEntry<IQuestLine>> getEntries() { throw new UnsupportedOperationException(); }
}
