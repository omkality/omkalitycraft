// Craft to Exile 2 keeps its story portals and instanced maps on the pack's own rules.
const omkTeleportRequests = new Map()
const omkTeleportLifetime = 60 * 1000
const OmkHomeTag = Java.loadClass('net.minecraft.nbt.CompoundTag')
const OmkHomePos = Java.loadClass('net.minecraft.core.BlockPos')
const OmkRtpHeight = Java.loadClass('net.minecraft.world.level.levelgen.Heightmap$Types')
const OmkRtpChunk = Java.loadClass('net.minecraft.world.level.chunk.ChunkStatus')
const OmkRtpBlocks = Java.loadClass('net.minecraft.world.level.block.Blocks')
const OmkRtpDirection = Java.loadClass('net.minecraft.core.Direction')
const OmkRtpClaims = Java.loadClass('io.github.flemmli97.flan.claim.ClaimStorage')
const omkHomesKey = 'omkalitycraft_cte2_homes'
const omkReturnKey = 'omkalitycraft_cte2_return'
const omkHomeLimit = 3
let omkRtp = null
let omkNextRtp = 0

function omkCanMeet(player) {
  return player && player.isAlive() && !player.isSpectator()
    && String(player.level.dimension) === 'minecraft:overworld'
}

function omkReply(player, text, result) {
  player.tell(text)
  return result
}

function omkPosition(player) {
  const point = new OmkHomeTag()
  point.putDouble('x', player.x)
  point.putDouble('y', player.y)
  point.putDouble('z', player.z)
  return point
}

function omkMove(player, x, y, z) {
  player.persistentData.put(omkReturnKey, omkPosition(player))
  player.teleportTo(x, y, z)
}

function omkListHomes(player) {
  const keys = player.persistentData.getCompound(omkHomesKey).getAllKeys()
  const names = []
  keys.forEach(name => names.push(String(name)))
  return omkReply(player, names.length ? 'Ваши дома: ' + names.sort().join(', ') : 'У вас пока нет сохранённых домов.', 1)
}

function omkSaveHome(player, homes, name) {
  if (!omkCanMeet(player) || player.level.noCollision(player, player.getBoundingBox().move(0, -0.05, 0))) {
    return omkReply(player, 'Встаньте на землю в Обычном мире, чтобы сохранить дом.', 0)
  }
  if (!homes.contains(name) && homes.getAllKeys().size() >= omkHomeLimit) {
    return omkReply(player, 'Можно сохранить до ' + omkHomeLimit + ' домов. Используйте /delhome <имя>.', 0)
  }
  homes.put(name, omkPosition(player))
  player.persistentData.put(omkHomesKey, homes)
  return omkReply(player, 'Дом «' + name + '» сохранён.', 1)
}

function omkInsideBorder(level, x, z) {
  const border = level.getWorldBorder()
  return x >= border.getMinX() && x < border.getMaxX() && z >= border.getMinZ() && z < border.getMaxZ()
}

function omkTravel(player, point, remember) {
  if (!omkCanMeet(player)) return false
  const x = point.getDouble('x'), y = point.getDouble('y'), z = point.getDouble('z')
  const level = player.level
  const pos = OmkHomePos.containing(x, y, z)
  const destination = player.getBoundingBox().move(x - player.x, y - player.y, z - player.z)
  if (!omkInsideBorder(level, x, z) || y < level.getMinBuildHeight() || y >= level.getMaxBuildHeight()) return false
  level.getChunkAt(pos)
  if (!level.noCollision(player, destination)) return false
  if (remember) omkMove(player, x, y, z)
  else player.teleportTo(x, y, z)
  return true
}

function omkRtpCandidate(level, request) {
  const spawn = level.getSharedSpawnPos()
  const angle = Math.random() * 6.283185307179586
  const distance = 256 + Math.random() * 1744
  request.x = Math.floor(Number(spawn.x) + distance * Math.cos(angle))
  request.z = Math.floor(Number(spawn.z) + distance * Math.sin(angle))
  request.remaining -= 1
  if (omkInsideBorder(level, request.x + 0.5, request.z + 0.5)) {
    request.chunk = level.getChunkSource().getChunkFuture(request.x >> 4, request.z >> 4, OmkRtpChunk.FULL, true)
  }
}

function omkRtpLanding(player, level, request) {
  const x = request.x, z = request.z
  const y = level.getHeight(OmkRtpHeight.MOTION_BLOCKING_NO_LEAVES, x, z)
  const pos = OmkHomePos.containing(x, y, z)
  const floor = pos.below()
  const state = level.getBlockState(floor)
  if (y - 1 < level.getMinBuildHeight() || y + 1 >= level.getMaxBuildHeight()
    || !state.getFluidState().isEmpty() || !state.isFaceSturdy(level, floor, OmkRtpDirection.UP)
    || state.is(OmkRtpBlocks.MAGMA_BLOCK) || state.is(OmkRtpBlocks.CACTUS)
    || state.is(OmkRtpBlocks.CAMPFIRE) || state.is(OmkRtpBlocks.SOUL_CAMPFIRE)
    || !level.getBlockState(pos).getFluidState().isEmpty()
    || !level.getBlockState(pos.above()).getFluidState().isEmpty()
    || OmkRtpClaims.get(level).getClaimAt(pos)) return false
  const destination = player.getBoundingBox().move(x + 0.5 - player.x, y - player.y, z + 0.5 - player.z)
  if (!level.noCollision(player, destination)) return false
  omkMove(player, x + 0.5, y, z + 0.5)
  return true
}

ServerEvents.tick(() => {
  const request = omkRtp
  if (!request) return
  const player = request.player
  if (!omkCanMeet(player)) {
    omkRtp = null
    return
  }
  if (Date.now() > request.deadline || (!request.chunk && request.remaining === 0)) {
    omkRtp = null
    omkReply(player, 'Не нашлась безопасная точка. Попробуйте /rtp чуть позже.', 0)
    return
  }
  try {
    if (!request.chunk) {
      omkRtpCandidate(player.level, request)
      return
    }
    if (!request.chunk.isDone()) return
    var loaded = request.chunk.getNow(null)
    request.chunk = null
    if (loaded && loaded.left().isPresent() && omkRtpLanding(player, player.level, request)) {
      omkRtp = null
      omkReply(player, 'Вы телепортированы в свободное место.', 1)
    }
  } catch (error) {
    omkRtp = null
    console.error('OmkalityCraft RTP: ' + error)
    omkReply(player, 'Телепорт сейчас недоступен.', 0)
  }
})

function omkUseHome(player, action, input) {
  const name = input.toLowerCase()
  if (name === 'list' && action === 'home') return omkListHomes(player)
  if (name === 'list' || !/^[a-zа-яё0-9_-]{1,24}$/.test(name)) {
    return omkReply(player, 'Имя дома: до 24 букв, цифр, дефисов или подчёркиваний.', 0)
  }
  const data = player.persistentData
  const homes = data.getCompound(omkHomesKey)
  if (action === 'sethome') return omkSaveHome(player, homes, name)
  if (!homes.contains(name, 10)) return omkReply(player, 'Дом «' + name + '» не найден.', 0)
  if (action === 'home') {
    if (!omkCanMeet(player)) return omkReply(player, 'Телепорт домой доступен в Обычном мире.', 0)
    return omkTravel(player, homes.getCompound(name), true)
      ? omkReply(player, 'Вы дома «' + name + '».', 1)
      : omkReply(player, 'Точка дома «' + name + '» недоступна.', 0)
  }
  homes.remove(name)
  data.put(omkHomesKey, homes)
  return omkReply(player, 'Дом «' + name + '» удалён.', 1)
}

function omkAnswerTeleport(ctx, accepted, expected) {
  const target = ctx.source.player
  const targetId = String(target.uuid)
  const request = omkTeleportRequests.get(targetId)
  if (!request || request.expires <= Date.now()) {
    omkTeleportRequests.delete(targetId)
    return omkReply(target, 'У вас нет активного запроса.', 0)
  }
  if (expected && request.senderName.toLowerCase() !== expected.toLowerCase()) {
    return omkReply(target, 'Активный запрос от ' + request.senderName + '.', 0)
  }
  omkTeleportRequests.delete(targetId)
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
  omkMove(sender, target.x, target.y, target.z)
  sender.tell('Вы рядом с игроком.')
  return omkReply(target, 'Игрок телепортирован к вам.', 1)
}

ServerEvents.commandRegistry(event => {
  const { commands: Commands, arguments: Arguments } = event
  const playerOnly = source => {
    const entity = source.getEntity()
    return entity != null && entity.isPlayer()
  }

  function registerHome(action) {
    event.register(Commands.literal(action).requires(playerOnly)
      .executes(ctx => omkUseHome(ctx.source.player, action, 'home'))
      .then(Commands.argument('name', Arguments.STRING.create(event))
        .executes(ctx => omkUseHome(ctx.source.player, action, String(Arguments.STRING.getResult(ctx, 'name'))))))
  }
  registerHome('sethome')
  registerHome('home')
  registerHome('delhome')
  event.register(Commands.literal('homes').requires(playerOnly)
    .executes(ctx => omkListHomes(ctx.source.player)))
  event.register(Commands.literal('spawn').requires(playerOnly)
    .executes(ctx => {
      const player = ctx.source.player
      if (!omkCanMeet(player)) return omkReply(player, 'Телепорт на спавн доступен в Обычном мире.', 0)
      const spawn = player.level.getSharedSpawnPos()
      omkMove(player, spawn.x + 0.5, spawn.y, spawn.z + 0.5)
      return omkReply(player, 'Вы на спавне проекта.', 1)
    }))
  event.register(Commands.literal('back').requires(playerOnly)
    .executes(ctx => {
      const player = ctx.source.player
      const data = player.persistentData
      if (!data.contains(omkReturnKey, 10)) return omkReply(player, 'Нет сохранённой точки возврата.', 0)
      if (!omkTravel(player, data.getCompound(omkReturnKey), false)) {
        return omkReply(player, 'Точка возврата недоступна из текущего положения.', 0)
      }
      data.remove(omkReturnKey)
      return omkReply(player, 'Вы вернулись в точку перед телепортом.', 1)
    }))
  event.register(Commands.literal('rtp').requires(playerOnly)
    .executes(ctx => {
      const player = ctx.source.player
      if (!omkCanMeet(player)) return omkReply(player, '/rtp доступна в Обычном мире.', 0)
      const now = Date.now()
      if (omkRtp || now < omkNextRtp) return omkReply(player, 'Попробуйте /rtp чуть позже.', 0)
      omkNextRtp = now + 15000
      omkRtp = { player: player, remaining: 3, deadline: now + 10000, chunk: null }
      return omkReply(player, 'Ищем безопасное место в Обычном мире…', 1)
    }))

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

  function registerAnswer(command, accepted) {
    event.register(Commands.literal(command).requires(playerOnly)
      .executes(ctx => omkAnswerTeleport(ctx, accepted, null))
      .then(Commands.argument('name', Arguments.STRING.create(event))
        .executes(ctx => omkAnswerTeleport(ctx, accepted, String(Arguments.STRING.getResult(ctx, 'name'))))))
  }
  registerAnswer('tpaccept', true)
  registerAnswer('tpdeny', false)
})

PlayerEvents.loggedOut(event => {
  const id = String(event.player.uuid)
  if (omkRtp && String(omkRtp.player.uuid) === id) omkRtp = null
  omkTeleportRequests.delete(id)
  for (const [target, request] of omkTeleportRequests) {
    if (request.senderId === id) omkTeleportRequests.delete(target)
  }
})
