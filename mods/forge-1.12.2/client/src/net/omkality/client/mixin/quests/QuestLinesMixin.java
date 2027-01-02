package net.omkality.client.mixin.quests;

import betterquesting.api.questing.IQuestLine;
import betterquesting.api2.client.gui.GuiScreenCanvas;
import betterquesting.api2.client.gui.panels.lists.CanvasQuestLine;
import betterquesting.api2.storage.DBEntry;
import java.util.List;
import net.minecraft.util.Tuple;
import net.omkality.client.quests.QuestNavigation;
import org.spongepowered.asm.mixin.Final;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Shadow;
import org.spongepowered.asm.mixin.Unique;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/** Attach to the player chapter page, including DJ2's optional BQ Tweaker replacement. */
@Mixin(targets = {
    "betterquesting.client.gui2.GuiQuestLines",
    "bqtweaker.client.gui.GuiQuestLinesOverride"
}, remap = false)
public abstract class QuestLinesMixin extends GuiScreenCanvas implements QuestNavigation.Book {
    @Shadow(remap = false) private CanvasQuestLine cvQuest;
    @Shadow(remap = false) private static int selectedLineId;
    @Shadow(remap = false) @Final private List<Tuple<DBEntry<IQuestLine>, Integer>> visChapters;
    @Shadow(remap = false) public abstract void refreshGui();
    @Unique private QuestNavigation omkality$navigation;

    private QuestLinesMixin() { super(null); }

    @Inject(method = "initPanel()V", at = @At("RETURN"))
    private void omkality$attach(CallbackInfo ci) {
        omkality$navigation = new QuestNavigation(this, getTransform(), cvQuest, visChapters);
        addPanel(omkality$navigation);
    }

    @Inject(method = "refreshGui()V", at = @At("RETURN"))
    private void omkality$refresh(CallbackInfo ci) {
        if (omkality$navigation != null) omkality$navigation.refresh();
    }

    /** Let Escape dismiss the picker before the base canvas closes the book. */
    @Override public void func_73869_a(char c, int key) {
        if (key == 1 && omkality$navigation != null && omkality$navigation.dismiss()) return;
        super.func_73869_a(c, key);
    }

    @Override public int omkality$chapter() { return selectedLineId; }

    @Override public void omkality$selectChapter(int id) {
        selectedLineId = id;
        refreshGui();
    }
}
