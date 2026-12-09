// The short in-game guide is private to the joining player or command sender.
const omkGuideSeen = 'omkalitycraft_cte2_guide_seen'

function omkShowGuide(player) {
  const quests = Text.gray('Квесты: ').append(Text.aqua(Text.keybind('key.ftbquests.quests')))
    .append(Text.gray(' открывает книгу FTB Quests.'))
  player.persistentData.putBoolean(omkGuideSeen, true)
  player.tell(Text.white('OmkalityCraft · Короткая памятка'))
  player.tell(quests)
  player.tell(Text.aqua('/sethome <имя>').append(Text.gray(' сохраняет дом, '))
    .append(Text.aqua('/home <имя>')).append(Text.gray(' возвращает домой. До 3 точек в Обычном мире.')))
  player.tell(Text.aqua('/homes').append(Text.gray(' показывает список, '))
    .append(Text.aqua('/spawn')).append(Text.gray(' возвращает на спавн.')))
  player.tell(Text.aqua('/tpa <ник>').append(Text.gray(' приглашает к телепорту; '))
    .append(Text.aqua('/tpaccept')).append(Text.gray(' принимает запрос. Оба игрока должны быть в Обычном мире.')))
  player.tell(Text.gray('Для привата щёлкните ПКМ золотой мотыгой по первому углу участка, затем по углу по диагонали.'))
  player.tell(Text.aqua('/flan info').append(Text.gray(' покажет владельца, '))
    .append(Text.aqua('/flan menu')).append(Text.gray(' откроет настройки участка.')))
  player.tell(Text.gray('Подробности в лаунчере, раздел «Памятка игрока» → «Приваты».'))
  player.tell(Text.aqua('/guide').append(Text.gray(' покажет эту памятку снова.')))
}

ServerEvents.commandRegistry(event => {
  event.register(event.commands.literal('guide').requires(source => {
    const entity = source.getEntity()
    return entity != null && entity.isPlayer()
  })
    .executes(ctx => {
      omkShowGuide(ctx.source.player)
      return 1
    }))
})

PlayerEvents.loggedIn(event => {
  const server = event.server
  const name = event.player.getGameProfile().getName()
  const id = String(event.player.uuid)
  if (event.player.persistentData.getBoolean(omkGuideSeen)) return
  server.scheduleInTicks(160, () => {
    const player = server.getPlayerList().getPlayerByName(name)
    if (player && String(player.uuid) === id && !player.persistentData.getBoolean(omkGuideSeen)) {
      omkShowGuide(player)
    }
  })
})
