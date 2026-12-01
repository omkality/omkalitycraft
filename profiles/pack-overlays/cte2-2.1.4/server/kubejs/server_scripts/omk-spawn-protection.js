// Flan 1.11.16. Use its admin claim so protection also works with an empty OP list.
const OmkClaimStorage = Java.loadClass('io.github.flemmli97.flan.claim.ClaimStorage')
const OmkClaimPermission = Java.loadClass('io.github.flemmli97.flan.api.permission.BuiltinPermission')
const OmkClaimPos = Java.loadClass('net.minecraft.core.BlockPos')
const omkSpawnClaim = 'Спавн OmkalityCraft'
const omkSpawnRadius = 24
let omkSpawnPolicyApplied = false

function protectOmkalitySpawn(claim) {
  for (const permission of [
    OmkClaimPermission.HURTPLAYER,
    OmkClaimPermission.ENDERMAN,
    OmkClaimPermission.WITHER,
    OmkClaimPermission.EXPLOSIONS,
  ]) {
    if (claim.permEnabled(permission) !== 0 && !claim.editGlobalPerms(null, permission, 0)) {
      throw new Error('OmkalityCraft spawn protection: could not deny ' + permission)
    }
  }
}

// Run once after startup and once after an explicit server-script reload.
ServerEvents.tick(event => {
  if (omkSpawnPolicyApplied) return
  const world = event.server.overworld()
  if (!world) return
  omkSpawnPolicyApplied = true
  const spawn = world.getSharedSpawnPos()
  const from = spawn.offset(-omkSpawnRadius, world.getMinBuildHeight() - spawn.y, -omkSpawnRadius)
  const to = spawn.offset(omkSpawnRadius, world.getMaxBuildHeight() - 1 - spawn.y, omkSpawnRadius)
  const storage = OmkClaimStorage.get(world)
  // Flan's getAdminClaims() throws before the first admin claim exists.
  const admins = storage.getClaims().get(null)
  const claims = admins ? admins.iterator() : null
  while (claims && claims.hasNext()) {
    const claim = claims.next()
    if (claim.getClaimName() !== omkSpawnClaim) continue
    const bounds = claim.getDimensions()
    if (bounds.minX() !== from.x || bounds.maxX() !== to.x
      || bounds.minZ() !== from.z || bounds.maxZ() !== to.z) {
      console.warn('OmkalityCraft spawn protection: existing claim and world spawn differ')
      return
    }
    protectOmkalitySpawn(claim)
    console.info('OmkalityCraft spawn protection: PvP and mob block damage disabled at ' + spawn.x + ', ' + spawn.z)
    return
  }
  const claim = storage.createAdminClaim(from, to, world, true)
  if (!claim) {
    console.warn('OmkalityCraft spawn protection: an existing claim overlaps the spawn square')
    return
  }
  claim.setClaimName(omkSpawnClaim)
  protectOmkalitySpawn(claim)
  console.info('OmkalityCraft spawn protection: 49 x 49 admin claim created at ' + spawn.x + ', ' + spawn.z)
})

EntityEvents.hurt(event => {
  const victim = event.entity
  if (!victim.isPlayer()) return
  const attacker = event.source.getEntity()
  if (!attacker || !attacker.isPlayer() || String(attacker.uuid) === String(victim.uuid)
    || String(attacker.level.dimension) !== 'minecraft:overworld') return
  const pos = OmkClaimPos.containing(attacker.x, attacker.y, attacker.z)
  const claim = OmkClaimStorage.get(attacker.level).getClaimAt(pos)
  if (claim && claim.isAdminClaim() && claim.getClaimName() === omkSpawnClaim
    && claim.permEnabled(OmkClaimPermission.HURTPLAYER) === 0) event.cancel()
})
