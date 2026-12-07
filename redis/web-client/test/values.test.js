const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const Redis = require('ioredis');

const { getKeyMeta, readKey, applyEdit } = require('../lib/values');
const { parseClusterSlots, keySlot } = require('../lib/redis-client');
const { createAudit } = require('../lib/audit');

const it = process.env.REDIS_IT ? test : test.skip;

function target() {
  const raw = process.env.REDIS_IT === '1' ? '127.0.0.1:6399' : process.env.REDIS_IT;
  const [host, port] = raw.split(':');
  return { host, port: Number(port) };
}

let client;

before(async () => {
  if (!process.env.REDIS_IT) return;
  const { host, port } = target();
  client = new Redis({ host, port });
  await client.ping();
});

after(async () => {
  if (!client) return;
  const keys = await client.keys('it-*');
  if (keys.length) await client.del(...keys);
  client.disconnect();
});

it('getKeyMeta：五类型 type 与 ttl 正确（无拓扑时不带 slot）', async () => {
  await client.set('it-meta-str', 'v', 'EX', 600);
  await client.hset('it-meta-hash', 'f', '1');
  await client.rpush('it-meta-list', 'a');
  await client.sadd('it-meta-set', 'm');
  await client.zadd('it-meta-zset', 1, 'm');

  const cases = {
    'it-meta-str': 'string',
    'it-meta-hash': 'hash',
    'it-meta-list': 'list',
    'it-meta-set': 'set',
    'it-meta-zset': 'zset',
  };
  for (const [key, type] of Object.entries(cases)) {
    const meta = await getKeyMeta(client, key, {});
    assert.equal(meta.exists, true, key);
    assert.equal(meta.type, type, key);
    assert.equal(meta.slot, undefined, key);
  }

  const strMeta = await getKeyMeta(client, 'it-meta-str', {});
  assert.ok(strMeta.ttl > 0 && strMeta.ttl <= 600);

  const missing = await getKeyMeta(client, 'it-not-exist', {});
  assert.deepEqual(missing, { exists: false });
});

it('getKeyMeta：有拓扑时给出 slot 与所属节点', async () => {
  const topology = parseClusterSlots([[0, 16383, ['10.0.0.9', 7001, 'id9']]]);
  const meta = await getKeyMeta(client, 'it-meta-str', { topology });
  assert.equal(typeof meta.slot, 'number');
  assert.deepEqual(meta.ownerNode, { host: '10.0.0.9', port: 7001 });
});

it('readKey：string 返回 utf8 值', async () => {
  await client.set('it-str', '净流入 +12.5');
  const r = await readKey(client, 'it-str', {});
  assert.equal(r.type, 'string');
  assert.equal(r.value.encoding, 'utf8');
  assert.equal(r.value.text, '净流入 +12.5');
  assert.equal(r.value.truncated, false);
  assert.equal(r.length, Buffer.byteLength('净流入 +12.5'));
});

it('readKey：大 value 截断', async () => {
  await client.set('it-big', 'x'.repeat(100 * 1024));
  const r = await readKey(client, 'it-big', {});
  assert.equal(r.type, 'string');
  assert.equal(r.value.truncated, true);
  assert.equal(r.value.text.length, 65536);
});

it('readKey：二进制 value 标记不可编辑', async () => {
  await client.set('it-bin', Buffer.from([0x0a, 0xff, 0x01]));
  const r = await readKey(client, 'it-bin', {});
  assert.equal(r.value.encoding, 'hex');
  assert.equal(r.value.editable, false);
});

it('readKey：hash 游标分页翻完不重复', async () => {
  const entries = {};
  const longVal = (i) => `v${i}-${'x'.repeat(80)}`; // 超过 hash-max-listpack-value(64B)，强制 hashtable 编码
  for (let i = 0; i < 200; i += 1) entries[`f${i}`] = longVal(i);
  await client.hset('it-hash', entries);

  const seen = new Set();
  let cursor = '0';
  let pages = 0;
  do {
    const r = await readKey(client, 'it-hash', { cursor, count: 20 });
    assert.equal(r.type, 'hash');
    for (const item of r.items) {
      const field = item.field.text;
      assert.equal(seen.has(field), false, `字段 ${field} 重复`);
      seen.add(field);
      assert.equal(item.value.text, longVal(Number(field.slice(1))));
    }
    cursor = r.cursor;
    pages += 1;
  } while (cursor !== '0' && pages < 10);

  assert.equal(seen.size, 200);
  assert.ok(pages >= 2);
});

it('readKey：list 按区间读取且下标正确', async () => {
  await client.del('it-list');
  await client.rpush('it-list', ...Array.from({ length: 10 }, (_, i) => `e${i}`));
  const r = await readKey(client, 'it-list', { start: 0, end: 4 });
  assert.equal(r.type, 'list');
  assert.equal(r.items.length, 5);
  assert.deepEqual(r.items[0], { index: 0, value: { encoding: 'utf8', text: 'e0', hex: null, editable: true, truncated: false } });
  assert.equal(r.items[4].value.text, 'e4');

  const r2 = await readKey(client, 'it-list', { start: 5, end: 9 });
  assert.equal(r2.items[0].index, 5);
  assert.equal(r2.items[4].index, 9);
});

it('readKey：set 返回成员', async () => {
  await client.sadd('it-set', 'm1', 'm2');
  const r = await readKey(client, 'it-set', {});
  assert.equal(r.type, 'set');
  assert.deepEqual(r.items.map((i) => i.text).sort(), ['m1', 'm2']);
});

it('readKey：zset 返回成员与 score', async () => {
  await client.zadd('it-zset', 1.5, 'a', 2.5, 'b');
  let r = await readKey(client, 'it-zset', {});
  while (r.cursor !== '0') r = await readKey(client, 'it-zset', { cursor: r.cursor });
  assert.equal(r.type, 'zset');
  const items = r.items.sort((x, y) => x.score - y.score);
  assert.deepEqual(items.map((i) => [i.member.text, i.score]), [['a', 1.5], ['b', 2.5]]);
});

it('readKey：key 不存在返回 exists:false', async () => {
  assert.deepEqual(await readKey(client, 'it-not-exist', {}), { exists: false });
});

// ---------- 写操作与审计留痕 ----------

async function tmpAudit() {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'rweb-audit-'));
  const file = path.join(dir, 'audit.log');
  return { file, audit: createAudit(file) };
}

it('applyEdit：setString 修改值、返回旧值并留痕', async () => {
  await client.set('it-w-str', 'old');
  const { file, audit } = await tmpAudit();
  const r = await applyEdit(client, 'it-w-str', { op: 'setString', value: 'new' }, {
    conn: { id: 'c1', name: '本地' },
    audit,
  });

  assert.equal(r.ok, true);
  assert.equal(r.oldValue.value.text, 'old');
  assert.equal(await client.get('it-w-str'), 'new');

  const rows = (await fs.readFile(file, 'utf8')).trim().split('\n');
  assert.equal(rows.length, 1);
  assert.equal(JSON.parse(rows[0]).command, 'setString');
});

it('applyEdit：hash 字段增删并返回字段旧值', async () => {
  await client.del('it-w-hash');
  await applyEdit(client, 'it-w-hash', { op: 'hset', field: 'f1', value: 'v1' }, { conn: {}, audit: null });
  assert.equal(await client.hget('it-w-hash', 'f1'), 'v1');

  const r = await applyEdit(client, 'it-w-hash', { op: 'hdel', field: 'f1' }, { conn: {}, audit: null });
  assert.equal(r.oldValue.value.text, 'v1');
  assert.equal(await client.hexists('it-w-hash', 'f1'), 0);
});

it('applyEdit：list 改下标、头尾插入与删除', async () => {
  await client.del('it-w-list');
  await client.rpush('it-w-list', 'a', 'b');
  await applyEdit(client, 'it-w-list', { op: 'lset', index: 0, value: 'A' }, { conn: {}, audit: null });
  assert.deepEqual(await client.lrange('it-w-list', 0, -1), ['A', 'b']);
  await applyEdit(client, 'it-w-list', { op: 'lpush', value: 'head' }, { conn: {}, audit: null });
  await applyEdit(client, 'it-w-list', { op: 'rpush', value: 'tail' }, { conn: {}, audit: null });
  assert.deepEqual(await client.lrange('it-w-list', 0, -1), ['head', 'A', 'b', 'tail']);
  await applyEdit(client, 'it-w-list', { op: 'lrem', value: 'A', count: 0 }, { conn: {}, audit: null });
  assert.deepEqual(await client.lrange('it-w-list', 0, -1), ['head', 'b', 'tail']);
});

it('applyEdit：set 增删成员', async () => {
  await client.del('it-w-set');
  await applyEdit(client, 'it-w-set', { op: 'sadd', member: 'm1' }, { conn: {}, audit: null });
  assert.equal(await client.sismember('it-w-set', 'm1'), 1);
  await applyEdit(client, 'it-w-set', { op: 'srem', member: 'm1' }, { conn: {}, audit: null });
  assert.equal(await client.sismember('it-w-set', 'm1'), 0);
});

it('applyEdit：zset 增改 score 与删除，返回旧 score', async () => {
  await client.del('it-w-zset');
  await applyEdit(client, 'it-w-zset', { op: 'zadd', member: 'm1', score: 1 }, { conn: {}, audit: null });
  assert.equal(await client.zscore('it-w-zset', 'm1'), '1');
  const r = await applyEdit(client, 'it-w-zset', { op: 'zadd', member: 'm1', score: 9 }, { conn: {}, audit: null });
  assert.equal(r.oldValue.score, '1');
  assert.equal(await client.zscore('it-w-zset', 'm1'), '9');
  await applyEdit(client, 'it-w-zset', { op: 'zrem', member: 'm1' }, { conn: {}, audit: null });
  assert.equal(await client.zscore('it-w-zset', 'm1'), null);
});

it('applyEdit：expire 与 persist 改变 TTL', async () => {
  await client.set('it-w-ttl', 'v');
  const r = await applyEdit(client, 'it-w-ttl', { op: 'expire', seconds: 600 }, { conn: {}, audit: null });
  assert.equal(r.oldValue.ttl, -1);
  assert.ok((await client.ttl('it-w-ttl')) > 0);
  await applyEdit(client, 'it-w-ttl', { op: 'persist' }, { conn: {}, audit: null });
  assert.equal(await client.ttl('it-w-ttl'), -1);
});

it('applyEdit：unlink 删除 key', async () => {
  await client.set('it-w-del', 'v');
  await applyEdit(client, 'it-w-del', { op: 'unlink' }, { conn: {}, audit: null });
  assert.equal(await client.exists('it-w-del'), 0);
});

it('applyEdit：create 新建 string 与 hash', async () => {
  await client.del('it-w-new-str', 'it-w-new-hash');
  await applyEdit(client, 'it-w-new-str', { op: 'create', type: 'string', value: 'v' }, { conn: {}, audit: null });
  assert.equal(await client.get('it-w-new-str'), 'v');
  await applyEdit(client, 'it-w-new-hash', { op: 'create', type: 'hash', field: 'f', value: '1' }, { conn: {}, audit: null });
  assert.equal(await client.hget('it-w-new-hash', 'f'), '1');
});

it('applyEdit：rename 单机成功', async () => {
  await client.set('it-w-old', 'v');
  await applyEdit(client, 'it-w-old', { op: 'rename', newKey: 'it-w-new' }, { conn: { cluster: false }, audit: null });
  assert.equal(await client.exists('it-w-old'), 0);
  assert.equal(await client.get('it-w-new'), 'v');
});

it('applyEdit：集群模式跨槽 rename 被拒绝且原值不变', async () => {
  assert.notEqual(keySlot('it-w-cross-a'), keySlot('it-w-cross-b'), '测试前提：两个 key 必须不同槽');
  await client.set('it-w-cross-a', 'v');
  await assert.rejects(
    () => applyEdit(client, 'it-w-cross-a', { op: 'rename', newKey: 'it-w-cross-b' }, { conn: { cluster: true }, audit: null }),
    (err) => err.status === 400 && /跨槽/.test(err.message)
  );
  assert.equal(await client.get('it-w-cross-a'), 'v');
});

it('applyEdit：二进制原值默认禁止文本覆盖，显式确认后允许（Review Focus 2）', async () => {
  await client.set('it-w-bin', Buffer.from([0x0a, 0xff]));
  await assert.rejects(
    () => applyEdit(client, 'it-w-bin', { op: 'setString', value: 'hello' }, { conn: {}, audit: null }),
    (err) => err.status === 400 && /UTF-8|二进制/.test(err.message)
  );
  assert.deepEqual([...(await client.getBuffer('it-w-bin'))], [0x0a, 0xff]);

  const r = await applyEdit(
    client,
    'it-w-bin',
    { op: 'setString', value: 'hello', confirmOverwriteBinary: true },
    { conn: {}, audit: null }
  );
  assert.equal(r.ok, true);
  assert.equal(await client.get('it-w-bin'), 'hello');
});

it('applyEdit：audit 写失败时返回 warning 且写操作仍生效', async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'rweb-audit-'));
  const blocker = path.join(dir, 'blocker');
  await fs.writeFile(blocker, 'x');
  const audit = createAudit(path.join(blocker, 'audit.log'));

  await client.set('it-w-warn', 'a');
  const r = await applyEdit(client, 'it-w-warn', { op: 'setString', value: 'b' }, { conn: {}, audit });
  assert.ok(r.warning && r.warning.length > 0);
  assert.equal(await client.get('it-w-warn'), 'b');
});

it('applyEdit：缺少 op 抛 400', async () => {
  await assert.rejects(() => applyEdit(client, 'it-w-x', {}, { conn: {}, audit: null }), (err) => err.status === 400);
});

// ---------- 最终审查修复：C1 / I1 / I2 ----------

it('C1：超大值截断后标记为不可编辑', async () => {
  await client.set('it-c1-big', 'x'.repeat(100 * 1024));
  const r = await readKey(client, 'it-c1-big', {});
  assert.equal(r.value.truncated, true);
  assert.equal(r.value.editable, false);
});

it('C1：覆盖超长旧值被拒绝（后端防线）', async () => {
  await client.set('it-c1-guard', 'x'.repeat(100 * 1024));
  await assert.rejects(
    () => applyEdit(client, 'it-c1-guard', { op: 'setString', value: 'short' }, { conn: {}, audit: null }),
    (err) => err.status === 400 && /64KB|截断|覆盖/.test(err.message)
  );
  assert.equal(await client.strlen('it-c1-guard'), 100 * 1024);
});

it('C1：confirmOverwriteBig 显式确认后允许覆盖超长旧值', async () => {
  await client.set('it-c1-guard2', 'x'.repeat(100 * 1024));
  const r = await applyEdit(
    client,
    'it-c1-guard2',
    { op: 'setString', value: 'short', confirmOverwriteBig: true },
    { conn: {}, audit: null }
  );
  assert.equal(r.ok, true);
  assert.equal(await client.get('it-c1-guard2'), 'short');
});

it('I1：create 支持 set 与 zset（member 字段）', async () => {
  await client.del('it-i1-set', 'it-i1-zset');
  await applyEdit(client, 'it-i1-set', { op: 'create', type: 'set', member: 'm1' }, { conn: {}, audit: null });
  assert.equal(await client.sismember('it-i1-set', 'm1'), 1);
  await applyEdit(client, 'it-i1-zset', { op: 'create', type: 'zset', member: 'm1', score: 2 }, { conn: {}, audit: null });
  assert.equal(await client.zscore('it-i1-zset', 'm1'), '2');
});

it('I2：二进制 hash 字段默认禁止覆盖', async () => {
  await client.del('it-i2-hash');
  await client.hset('it-i2-hash', 'f', Buffer.from([0x0a, 0xff]));
  await assert.rejects(
    () => applyEdit(client, 'it-i2-hash', { op: 'hset', field: 'f', value: '' }, { conn: {}, audit: null }),
    (err) => err.status === 400 && /UTF-8|二进制/.test(err.message)
  );
  assert.deepEqual([...(await client.hgetBuffer('it-i2-hash', 'f'))], [0x0a, 0xff]);
});

it('I2：二进制 list 元素默认禁止 lset 覆盖', async () => {
  await client.del('it-i2-list');
  await client.rpush('it-i2-list', Buffer.from([0x0a, 0xff]));
  await assert.rejects(
    () => applyEdit(client, 'it-i2-list', { op: 'lset', index: 0, value: 'x' }, { conn: {}, audit: null }),
    (err) => err.status === 400 && /UTF-8|二进制/.test(err.message)
  );
  assert.deepEqual([...(await client.lindexBuffer('it-i2-list', 0))], [0x0a, 0xff]);
});
