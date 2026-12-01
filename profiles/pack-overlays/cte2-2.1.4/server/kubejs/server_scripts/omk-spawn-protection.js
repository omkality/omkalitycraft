// Flan 1.11.16. Use its admin claim so protection also works with an empty OP list.
const OmkClaimStorage = Java.loadClass('io.github.flemmli97.flan.claim.ClaimStorage')
const omkSpawnClaim = 'Спавн OmkalityCraft'
const omkSpawnRadius = 24

ServerEvents.loaded(event => {
  const world = event.server.overworld()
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
    } else {
      console.info('OmkalityCraft spawn protection: existing claim verified at ' + spawn.x + ', ' + spawn.z)
    }
    return
  }
  const claim = storage.createAdminClaim(from, to, world, true)
  if (!claim) {
    console.warn('OmkalityCraft spawn protection: an existing claim overlaps the spawn square')
    return
  }
  claim.setClaimName(omkSpawnClaim)
  console.info('OmkalityCraft spawn protection: 49 x 49 admin claim created at ' + spawn.x + ', ' + spawn.z)
})
