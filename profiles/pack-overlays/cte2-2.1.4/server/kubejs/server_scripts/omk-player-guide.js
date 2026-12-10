// The short in-game guide is private to the joining player or command sender.
const OmkGuideStats = Java.loadClass('net.minecraft.stats.Stats')
const omkGuideLast = 'omkalitycraft_cte2_guide_at'
const omkGuidePlayTicks = 3 * 60 * 60 * 20
const omkGuideInterval = 30 * 60 * 1000

function omkShowGuide(player) {
  const quests = Text.gray('Квесты: ').append(Text.aqua(Text.keybind('key.ftbquests.quests')))
    .append(Text.gray(' открывает книгу FTB Quests.'))
  player.persistentData.putLong(omkGuideLast, Date.now())
  player.tell(Text.white('OmkalityCraft · Короткая памятка'))
  player.tell(quests)
  player.tell(Text.aqua('/sethome <имя>').append(Text.gray(' сохраняет дом, '))
    .append(Text.aqua('/home <имя>')).append(Text.gray(' возвращает домой. До 3 точек в Обычном мире.')))
  player.tell(Text.aqua('/homes').append(Text.gray(' показывает список, '))
    .append(Text.aqua('/delhome <имя>')).append(Text.gray(' удаляет дом.')))
  player.tell(Text.aqua('/spawn').append(Text.gray(' возвращает на спавн, '))
    .append(Text.aqua('/rtp')).append(Text.gray(' ищет безопасное место, '))
    .append(Text.aqua('/back')).append(Text.gray(' возвращает назад.')))
  player.tell(Text.aqua('/tpa <ник>').append(Text.gray(' приглашает к телепорту; '))
    .append(Text.aqua('/tpaccept')).append(Text.gray(' принимает запрос, '))
    .append(Text.aqua('/tpdeny')).append(Text.gray(' отклоняет. Оба игрока должны быть в Обычном мире.')))
  player.tell(Text.aqua('/rghelp').append(Text.gray(' показывает, как занять участок и выдать доступ.')))
}

function omkShowClaimGuide(player) {
  player.tell(Text.white('OmkalityCraft · Приваты'))
  player.tell(Text.gray('Для привата щёлкните ПКМ золотой мотыгой по первому углу участка, затем по углу по диагонали.'))
  player.tell(Text.aqua('/flan info').append(Text.gray(' покажет владельца, '))
    .append(Text.aqua('/flan menu')).append(Text.gray(' откроет настройки участка.')))
  player.tell(Text.gray('Подробности в лаунчере, раздел «Памятка игрока» → «Приваты».'))
}

ServerEvents.commandRegistry(event => {
  for (const [command, show] of [['guide', omkShowGuide], ['rghelp', omkShowClaimGuide]]) {
    event.register(event.commands.literal(command).requires(source => {
      const entity = source.getEntity()
      return entity != null && entity.isPlayer()
    }).executes(ctx => {
      show(ctx.source.player)
      return 1
    }))
  }
})

PlayerEvents.loggedIn(event => {
  const server = event.server
  const name = event.player.getGameProfile().getName()
  const id = String(event.player.uuid)
  server.scheduleInTicks(160, () => {
    const player = server.getPlayerList().getPlayerByName(name)
    if (player && String(player.uuid) === id
      && player.getStats().getValue(OmkGuideStats.CUSTOM.get(OmkGuideStats.PLAY_TIME)) < omkGuidePlayTicks
      && Date.now() - player.persistentData.getLong(omkGuideLast) >= omkGuideInterval) {
      omkShowGuide(player)
    }
  })
})
