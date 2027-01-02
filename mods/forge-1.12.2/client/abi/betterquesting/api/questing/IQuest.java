package betterquesting.api.questing;

import betterquesting.api.properties.IPropertyType;
import betterquesting.api2.storage.IDatabaseNBT;
import java.util.UUID;

/** Compile-only Better Questing signature. */
public interface IQuest {
    <T> T getProperty(IPropertyType<T> type);
    boolean isComplete(UUID player);
    IDatabaseNBT getTasks();
    IDatabaseNBT getRewards();
    int[] getRequirements();
}
