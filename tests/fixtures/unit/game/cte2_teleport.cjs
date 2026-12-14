const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')

class Tag {
  constructor() { this.tags = new Map() }
  put(k, v) { this.tags.set(k, v) }
  putString(k, v) { this.put(k, v) }
  putDouble(k, v) { this.put(k, v) }
  getString(k) { return this.tags.get(k) }
  getDouble(k) { return this.tags.get(k) }
  getCompound(k) { return this.tags.get(k) || new Tag() }
  getAllKeys() { const keys = this.tags; return { size: () => keys.size, forEach: fn => keys.forEach((v, k) => fn(k)) } }
  contains(k) { return this.tags.has(k) }
  remove(k) { this.tags.delete(k) }
}

function level(dimension) {
  return {
    dimension, getWorldBorder: () => ({
      getMinX: () => -1000, getMaxX: () => 1000, getMinZ: () => -1000, getMaxZ: () => 1000,
    }),
    getMinBuildHeight: () => -64, getMaxBuildHeight: () => 320,
    getChunkAt: () => {}, noCollision: () => false,
    getBlockCollisions: () => ({ iterator: () => ({ hasNext: () => false }) }),
  }
}

const overworld = level('minecraft:overworld')
const nether = level('minecraft:the_nether')
const twilight = level('twilightforest:twilight_forest')
const dungeon = level('mmorpg:dungeon')
const worlds = [overworld, nether, twilight, dungeon]
const players = new Map()
const server = {
  getLevel: id => worlds.find(world => world.dimension === String(id)),
  getPlayerList: () => ({ getPlayerByName: name => players.get(name) }),
}

function player(name, start, x) {
  const p = {
    uuid: name, x, y: 64, z: 12, level: start, persistentData: new Tag(),
    isAlive: () => true, isSpectator: () => false, isPlayer: () => true,
    getServer: () => server, tell: () => {}, getGameProfile: () => ({ getName: () => name }),
    yaw: 20, pitch: 10, getBbHeight: () => 1.8,
    getBoundingBox: () => ({ move: () => ({}) }),
    teleportTo(...args) {
      if (args.length === 6) {
        const dimension = args.shift()
        this.level = worlds.find(world => world.dimension === dimension)
        assert.ok(this.level, 'KubeJS expects a dimension identifier')
        assert.deepEqual(args.slice(3), [this.yaw, this.pitch])
      }
      ;[this.x, this.y, this.z] = args
    },
  }
  players.set(name, p)
  return p
}

function command(name) {
  return {
    name, requires() { return this }, executes(run) { this.execute = run; return this },
    then(child) { this.child = child; return this },
  }
}
const argument = { create: () => null, getResult: ctx => ctx.arg }
const registry = new Map()
class DimensionId {
  constructor(value) { this.value = value }
  toString() { return this.value }
}
const sandbox = {
  Java: {
    loadClass: name => {
      if (name.endsWith('CompoundTag')) return Tag
      if (name.endsWith('ResourceLocation')) return DimensionId
      return { containing: () => ({}) }
    },
  },
  PlayerEvents: { loggedOut() {} },
  ServerEvents: {
    tick() {},
    commandRegistry(register) {
      register({
        commands: { literal: command, argument: command },
        arguments: { STRING: argument, PLAYER: argument },
        register: node => registry.set(node.name, node),
      })
    },
  },
}
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox)
function run(name, player, arg) {
  const command = registry.get(name)
  return (arg === undefined ? command.execute : command.child.execute)({
    source: { player, server }, arg,
  })
}

const alex = player('Alex', overworld, 13)
const old = new Tag()
old.putDouble('x', 21); old.putDouble('y', 64); old.putDouble('z', 12)
const homes = new Tag()
homes.put('home', old)
alex.persistentData.put('omkalitycraft_cte2_homes', homes)
alex.level = nether
assert.equal(run('home', alex), 1)
assert.equal(alex.level, overworld)
assert.equal(alex.x, 21)
assert.equal(run('back', alex), 1)
assert.equal(alex.level, nether)
assert.equal(run('sethome', alex, 'nether'), 1)
alex.level = twilight
assert.equal(run('home', alex, 'nether'), 1)
assert.equal(alex.level, nether)

const bob = player('Bob', twilight, 29)
assert.equal(run('tpa', alex, bob), 1)
assert.equal(run('tpdeny', bob), 1)
assert.equal(alex.level, nether)
assert.equal(run('tpa', alex, bob), 1)
assert.equal(run('tpaccept', bob), 1)
assert.equal(alex.level, twilight)
assert.equal(alex.x, 29)
assert.equal(run('back', alex), 1)
assert.equal(alex.level, nether)
assert.equal(run('rtp', alex), 0)
assert.equal(run('tpa', alex, bob), 1)
bob.level = dungeon
assert.equal(run('tpaccept', bob), 0)
assert.equal(run('tpa', alex, bob), 0)
assert.equal(alex.level, nether)
