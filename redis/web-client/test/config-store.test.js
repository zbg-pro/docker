const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

const {
  createConfigStore,
  sanitize,
  validateConnection,
  ValidationError,
} = require('../lib/config-store');

async function freshStore() {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'rweb-config-'));
  const file = path.join(dir, 'connections.json');
  return { dir, file, store: createConfigStore(file) };
}

function sampleConn(overrides = {}) {
  return {
    name: '测试集群',
    host: 'zh-redis-cluster-1.idc-dev.bitv-ex.com',
    port: 7001,
    password: 'secret',
    tls: true,
    caCertPath: '/tmp/certs/redis/ca.pem',
    skipHostnameVerify: true,
    cluster: true,
    db: 0,
    ...overrides,
  };
}

test('create 返回带 id 的连接并持久化到文件', async () => {
  const { file, store } = await freshStore();
  const created = await store.create(sampleConn());

  assert.match(created.id, /^[0-9a-f-]{36}$/);
  const raw = JSON.parse(await fs.readFile(file, 'utf8'));
  assert.equal(raw.length, 1);
  assert.equal(raw[0].id, created.id);
  assert.equal(raw[0].name, '测试集群');
});

test('list 返回全部连接（先新建 2 条再 list）', async () => {
  const { store } = await freshStore();
  await store.create(sampleConn({ name: 'A' }));
  await store.create(sampleConn({ name: 'B' }));

  const all = await store.list();
  assert.equal(all.length, 2);
  assert.deepEqual(all.map((c) => c.name).sort(), ['A', 'B']);
});

test('文件不存在时 list 返回空数组', async () => {
  const { store } = await freshStore();
  assert.deepEqual(await store.list(), []);
});

test('update 局部更新且不动未传字段', async () => {
  const { store } = await freshStore();
  const created = await store.create(sampleConn());
  const updated = await store.update(created.id, { name: '改名' });

  assert.equal(updated.name, '改名');
  assert.equal(updated.host, sampleConn().host);
  assert.equal(updated.id, created.id);
  assert.equal((await store.get(created.id)).name, '改名');
});

test('remove 后 get 返回 undefined', async () => {
  const { store } = await freshStore();
  const created = await store.create(sampleConn());
  await store.remove(created.id);
  assert.equal(await store.get(created.id), undefined);
});

test('sanitize 移除密码并给出 hasPassword', async () => {
  const withPwd = sanitize(sampleConn());
  assert.equal(withPwd.password, undefined);
  assert.equal(withPwd.hasPassword, true);

  const noPwd = sanitize(sampleConn({ password: '' }));
  assert.equal(noPwd.hasPassword, false);
});

test('validateConnection：缺 name 抛 400', () => {
  assert.throws(
    () => validateConnection(sampleConn({ name: '  ' })),
    (err) => err instanceof ValidationError && err.status === 400
  );
});

test('validateConnection：非法 port 抛 400', () => {
  for (const port of [0, -1, 70000, 'abc']) {
    assert.throws(
      () => validateConnection(sampleConn({ port })),
      (err) => err.status === 400,
      `port=${port} 应被拒绝`
    );
  }
});

test('validateConnection：集群模式 db 必须为 0', () => {
  assert.throws(
    () => validateConnection(sampleConn({ cluster: true, db: 1 })),
    (err) => err.status === 400
  );
  assert.doesNotThrow(() => validateConnection(sampleConn({ cluster: false, db: 1 })));
});
