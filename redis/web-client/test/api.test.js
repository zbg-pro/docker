const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const Redis = require('ioredis');

const { createConfigStore } = require('../lib/config-store');
const { createScanner } = require('../lib/scanner');
const { createAudit } = require('../lib/audit');
const { createApp } = require('../server');

const it = process.env.REDIS_IT ? test : test.skip;

const redisHost = '127.0.0.1';
const redisPort = 6399;

let server;
let base;
let store;
let auditFile;
let redisClient;
let connId;

const connBody = {
  name: '本地测试',
  host: redisHost,
  port: redisPort,
  password: '',
  tls: false,
  caCertPath: '',
  skipHostnameVerify: false,
  cluster: false,
  db: 0,
};

async function jsonFetch(url, options = {}) {
  const res = await fetch(`${base}${url}`, options);
  const body = await res.json();
  return { status: res.status, body };
}

before(async () => {
  if (!process.env.REDIS_IT) return;
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'rweb-api-'));
  store = createConfigStore(path.join(dir, 'connections.json'));
  auditFile = path.join(dir, 'audit.log');

  const app = createApp({ store, scanner: createScanner(), audit: createAudit(auditFile) });
  server = await new Promise((resolve) => {
    const s = app.listen(0, '127.0.0.1', () => resolve(s));
  });
  base = `http://127.0.0.1:${server.address().port}`;

  redisClient = new Redis({ host: redisHost, port: redisPort });
  await redisClient.ping();
});

after(async () => {
  if (!server) return;
  const keys = await redisClient.keys('itapi-*');
  if (keys.length) await redisClient.del(...keys);
  redisClient.disconnect();
  require('../lib/redis-client').closeAll();
  await new Promise((resolve) => server.close(resolve));
});

it('未知路由返回 404 中文提示', async () => {
  const { status, body } = await jsonFetch('/api/nope');
  assert.equal(status, 404);
  assert.match(body.message, /不存在/);
});

it('缺少 connId 返回 400', async () => {
  const { status, body } = await jsonFetch('/api/keys');
  assert.equal(status, 400);
  assert.match(body.message, /connId/);
});

it('连接 CRUD：创建返回脱敏对象并持久化', async () => {
  const { status, body } = await jsonFetch('/api/connections', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ ...connBody, password: 'secret' }),
  });
  assert.equal(status, 201);
  assert.equal(body.password, undefined);
  assert.equal(body.hasPassword, true);
  connId = body.id;

  const list = await jsonFetch('/api/connections');
  assert.equal(list.body.length, 1);
  assert.equal(list.body[0].id, connId);
});

it('测试连接接口返回 ok:true 与拓扑', async () => {
  const { status, body } = await jsonFetch(`/api/connections/${connId}/test`, { method: 'POST' });
  assert.equal(status, 200);
  assert.equal(body.ok, true);
  assert.deepEqual(body.topology, []);
});

it('更新连接时 password=__KEEP__ 保持原密码', async () => {
  const { status } = await jsonFetch(`/api/connections/${connId}`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ name: '改名后的连接', password: '__KEEP__' }),
  });
  assert.equal(status, 200);
  const saved = await store.get(connId);
  assert.equal(saved.name, '改名后的连接');
  assert.equal(saved.password, 'secret');
});

it('GET /api/connections?withPassword=1 返回含密码（供浏览器缓存同步）', async () => {
  const plain = await jsonFetch('/api/connections');
  assert.equal(plain.body.find((c) => c.id === connId).password, undefined);

  const full = await jsonFetch('/api/connections?withPassword=1');
  assert.equal(full.body.find((c) => c.id === connId).password, 'secret');
});

it('连接失败的 test 返回 ok:false 中文原因', async () => {
  const created = await jsonFetch('/api/connections', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ ...connBody, name: '坏连接', port: 1 }),
  });
  const { body } = await jsonFetch(`/api/connections/${created.body.id}/test`, { method: 'POST' });
  assert.equal(body.ok, false);
  assert.ok(body.message.length > 0);
});

it('GET /api/keys：首次返回 sessionId，翻页后 done 且收集全部 key', async () => {
  for (let i = 0; i < 5; i += 1) await redisClient.set(`itapi-k${i}`, 'v');

  const first = await jsonFetch(`/api/keys?connId=${connId}&pattern=itapi-k*&count=2`);
  assert.equal(first.status, 200);
  assert.ok(first.body.sessionId);
  assert.ok(first.body.keys.length >= 1);
  assert.ok(first.body.keys[0].type);

  const collected = new Set(first.body.keys.map((k) => k.key));
  let sessionId = first.body.sessionId;
  let done = first.body.done;
  for (let hop = 0; hop < 10 && !done; hop += 1) {
    const page = await jsonFetch(`/api/keys?connId=${connId}&pattern=itapi-k*&count=2&sessionId=${sessionId}`);
    for (const k of page.body.keys) collected.add(k.key);
    done = page.body.done;
  }
  assert.equal(done, true);
  assert.deepEqual([...collected].sort(), ['itapi-k0', 'itapi-k1', 'itapi-k2', 'itapi-k3', 'itapi-k4']);
});

it('GET /api/key：返回 hash 详情结构', async () => {
  await redisClient.del('itapi-hash');
  await redisClient.hset('itapi-hash', { a: '1', b: '2' });
  const { status, body } = await jsonFetch(`/api/key?connId=${connId}&key=itapi-hash`);
  assert.equal(status, 200);
  assert.equal(body.type, 'hash');
  assert.equal(body.meta.type, 'hash');
  assert.equal(body.items.length, 2);
});

it('POST /api/key/edit：修改 string 并写入 audit.log', async () => {
  await redisClient.set('itapi-edit', 'old');
  const { status, body } = await jsonFetch('/api/key/edit', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ connId, key: 'itapi-edit', edit: { op: 'setString', value: 'new' } }),
  });
  assert.equal(status, 200);
  assert.equal(body.ok, true);
  assert.equal(body.oldValue.value.text, 'old');
  assert.equal(await redisClient.get('itapi-edit'), 'new');

  const log = await fs.readFile(auditFile, 'utf8');
  assert.match(log, /itapi-edit/);
});

it('POST /api/key/edit：二进制原值文本覆盖返回 400 且值未变（Review Focus 2）', async () => {
  await redisClient.set('itapi-bin', Buffer.from([0x0a, 0xff]));
  const { status, body } = await jsonFetch('/api/key/edit', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ connId, key: 'itapi-bin', edit: { op: 'setString', value: 'x' } }),
  });
  assert.equal(status, 400);
  assert.match(body.message, /UTF-8|二进制/);
  assert.deepEqual([...(await redisClient.getBuffer('itapi-bin'))], [0x0a, 0xff]);
});

it('GET /api/topology：单机连接返回空拓扑', async () => {
  const { status, body } = await jsonFetch(`/api/topology?connId=${connId}`);
  assert.equal(status, 200);
  assert.deepEqual(body.masters, []);
});

it('GET /api/keys：scanCount/rounds 生效值回显', async () => {
  const { status, body } = await jsonFetch(
    `/api/keys?connId=${connId}&pattern=itapi-k*&count=2&scanCount=2000&rounds=50`
  );
  assert.equal(status, 200);
  assert.equal(body.scanCount, 2000);
  assert.equal(body.rounds, 50);
});

it('GET /api/keys：scanCount 越界 clamp 到 100–50000，缺省 5000', async () => {
  const low = await jsonFetch(`/api/keys?connId=${connId}&pattern=itapi-k*&count=2&scanCount=50`);
  assert.equal(low.status, 200);
  assert.equal(low.body.scanCount, 100);

  const high = await jsonFetch(`/api/keys?connId=${connId}&pattern=itapi-k*&count=2&scanCount=999999`);
  assert.equal(high.status, 200);
  assert.equal(high.body.scanCount, 50000);

  const dflt = await jsonFetch(`/api/keys?connId=${connId}&pattern=itapi-k*&count=2`);
  assert.equal(dflt.status, 200);
  assert.equal(dflt.body.scanCount, 5000);
  assert.equal(dflt.body.rounds, 100);

  const bad = await jsonFetch(`/api/keys?connId=${connId}&pattern=itapi-k*&count=2&scanCount=abc`);
  assert.equal(bad.status, 200);
  assert.equal(bad.body.scanCount, 5000);
});

it('DELETE /api/connections/:id 删除后列表不再包含该连接', async () => {
  const { body } = await jsonFetch(`/api/connections/${connId}`, { method: 'DELETE' });
  assert.equal(body.ok, true);
  const list = await jsonFetch('/api/connections');
  assert.equal(list.body.some((c) => c.id === connId), false);
});
