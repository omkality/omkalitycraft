// The owner service sends a snapshot of its existing project rules.
const omkRulesPath = 'kubejs/config/omk-project-moderation.json'
const omkReceiptPath = 'kubejs/config/omk-project-moderation.applied.json'
let omkRules = { bans: {}, mutes: {} }
let omkNextRead = 0

function omkActiveBan(player, rules, now) {
  const ban = rules.bans[String(player.uuid)]
  if (ban && ban.expires * 1000 > now) {
    player.kick(Text.of(ban.reason))
  }
}

ServerEvents.tick(event => {
  const now = Date.now()
  if (now < omkNextRead) return
  omkNextRead = now + 1000
  let rules
  try {
    rules = JSON.parse(JsonIO.readString(omkRulesPath))
  } catch (error) {
    // Keep the last complete snapshot when a read fails.
    return
  }
  if (!rules || !rules.bans || !rules.mutes || !rules.store || !rules.revision) return
  if (rules.store === omkRules.store && rules.revision === omkRules.revision) return
  event.server.players.forEach(player => omkActiveBan(player, rules, now))
  JsonIO.write(omkReceiptPath, JsonIO.of({ store: rules.store, revision: rules.revision }))
  omkRules = rules
})

PlayerEvents.loggedIn(event => {
  const player = event.player
  // The join event runs before the login sequence finishes.
  event.server.scheduleInTicks(1, () => omkActiveBan(player, omkRules, Date.now()))
})

PlayerEvents.chat(event => {
  const expires = omkRules.mutes[String(event.player.uuid)]
  if (expires * 1000 > Date.now()) {
    event.cancel()
    event.player.tell('Вам временно запрещено писать в чат.')
  }
})
