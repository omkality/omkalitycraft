package betterquesting.api.questing;

import betterquesting.api2.storage.DBEntry;
import java.util.List;

/** Compile-only Better Questing signature. */
public interface IQuestLine {
    List<DBEntry<?>> getEntries();
    Object getValue(int id);
    String getUnlocalisedName();
}
