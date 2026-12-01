// Craft to Exile 2 keeps its story portals and instanced maps on the pack's own rules.
const omkTeleportRequests = new Map()
const omkTeleportLifetime = 60 * 1000

function omkCanMeet(player) {
  return player && player.isAlive() && !player.isSpectator()
    && String(player.level.dimension) === 'minecraft:overworld'
}

function omkReply(player, text, result) {
  player.tell(text)
  return result
}

function omkAnswerTeleport(ctx, accepted) {
  const target = ctx.source.player
  const targetId = String(target.uuid)
  const request = omkTeleportRequests.get(targetId)
  omkTeleportRequests.delete(targetId)
  if (!request || request.expires <= Date.now()) {
    return omkReply(target, 'У вас нет активного запроса.', 0)
  }
  const sender = ctx.source.server.getPlayerList().getPlayerByName(request.senderName)
  if (!sender || String(sender.uuid) !== request.senderId) {
    return omkReply(target, 'Игрок уже вышел.', 0)
  }
  if (!accepted) {
    sender.tell('Запрос на телепорт отклонён.')
    return omkReply(target, 'Запрос отклонён.', 1)
  }
  if (!omkCanMeet(sender) || !omkCanMeet(target)) {
    return omkReply(target, 'Оба игрока должны быть в Обычном мире.', 0)
  }
  sender.teleportTo(target.x, target.y, target.z)
  sender.tell('Вы рядом с игроком.')
  return omkReply(target, 'Игрок телепортирован к вам.', 1)
}

ServerEvents.commandRegistry(event => {
  const { commands: Commands, arguments: Arguments } = event
  const playerOnly = source => source.player != null

  event.register(Commands.literal('tpa').requires(playerOnly)
    .then(Commands.argument('player', Arguments.PLAYER.create(event))
      .executes(ctx => {
        const sender = ctx.source.player
        const target = Arguments.PLAYER.getResult(ctx, 'player')
        const senderId = String(sender.uuid)
        const targetId = String(target.uuid)
        if (senderId === targetId) {
          return omkReply(sender, 'Выберите другого игрока.', 0)
        }
        if (!omkCanMeet(sender) || !omkCanMeet(target)) {
          return omkReply(sender, 'Оба игрока должны быть в Обычном мире.', 0)
        }
        const now = Date.now()
        for (const [id, request] of omkTeleportRequests) {
          if (request.expires <= now) omkTeleportRequests.delete(id)
        }
        if (omkTeleportRequests.has(targetId)
          || Array.from(omkTeleportRequests.values()).some(request => request.senderId === senderId)) {
          return omkReply(sender, 'Сначала дождитесь ответа на предыдущий запрос.', 0)
        }
        const senderName = sender.getGameProfile().getName()
        omkTeleportRequests.set(targetId, { senderId: senderId, senderName: senderName, expires: now + omkTeleportLifetime })
        target.tell(senderName + ' хочет телепортироваться к вам. /tpaccept принять, /tpdeny отклонить. Срок 60 секунд.')
        return omkReply(sender, 'Запрос отправлен.', 1)
      })
    )
  )

  event.register(Commands.literal('tpaccept').requires(playerOnly)
    .executes(ctx => omkAnswerTeleport(ctx, true)))
  event.register(Commands.literal('tpdeny').requires(playerOnly)
    .executes(ctx => omkAnswerTeleport(ctx, false)))
})

PlayerEvents.loggedOut(event => {
  const id = String(event.player.uuid)
  omkTeleportRequests.delete(id)
  for (const [target, request] of omkTeleportRequests) {
    if (request.senderId === id) omkTeleportRequests.delete(target)
  }
})
