const OmkDisconnectText = Java.loadClass('net.minecraft.network.chat.Component')
const omkWorldNames = {
  'minecraft:overworld': 'Обычный мир',
  'minecraft:the_nether': 'Нижний мир',
  'minecraft:the_end': 'Край',
}

function omkShowOnlinePlayTime(player, server) {
  const rows = []
  server.getPlayerList().getPlayers().forEach(online => {
    const ticks = online.getStats().getPlayTime()
    rows.push({ name: String(online.getGameProfile().getName()), ticks: ticks })
  })
  rows.sort((a, b) => b.ticks - a.ticks || a.name.localeCompare(b.name))
  player.tell('Игровое время игроков онлайн')
  rows.slice(0, 10).forEach((row, i) => {
    const minutes = Math.floor(row.ticks / 1200)
    player.tell((i + 1) + '. ' + row.name + ' · ' + Math.floor(minutes / 60) + ' ч ' + minutes % 60 + ' мин')
  })
  return 1
}

ServerEvents.commandRegistry(event => {
  const Commands = event.commands
  const playerOnly = source => {
    const entity = source.getEntity()
    return entity != null && entity.isPlayer()
  }
  event.register(Commands.literal('world').requires(playerOnly).executes(ctx => {
    const player = ctx.source.player
    const id = String(player.level.dimension)
    player.tell('Текущий мир · ' + (omkWorldNames[id] || id))
    return 1
  }))
  const played = ctx => omkShowOnlinePlayTime(ctx.source.player, ctx.source.server)
  event.register(Commands.literal('leaderboards').requires(playerOnly).executes(played)
    .then(Commands.literal('ftbutilities:time_played').executes(played)))
  event.register(Commands.literal('kickme').requires(playerOnly).executes(ctx => {
    ctx.source.player.connection.disconnect(OmkDisconnectText.literal('Вы вышли с сервера.'))
    return 1
  }))
})
