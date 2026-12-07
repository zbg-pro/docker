const { test } = require('node:test');
const assert = require('node:assert/strict');

const {
  buildTlsOptions,
  buildRedisOptions,
  parseClusterSlots,
  findSlotOwner,
  keySlot,
  explainTlsError,
  explainClusterFailure,
} = require('../lib/redis-client');

const CA = '-----BEGIN CERTIFICATE-----\nMIIBdummy\n-----END CERTIFICATE-----\n';

function conn(overrides = {}) {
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

const SLOTS_SAMPLE = [
  [0, 5460, ['10.80.5.36', 7006, 'id36'], ['10.80.5.33', 7003, 'id33']],
  [5461, 10922, ['10.80.5.34', 7004, 'id34']],
  [10923, 16383, ['10.80.5.35', 7005, 'id35'], ['10.80.5.32', 7002, 'id32']],
];

test('buildTlsOptions：TLS 开启时返回 ca 且覆盖 checkServerIdentity', () => {
  const opts = buildTlsOptions(conn(), CA);
  assert.equal(opts.ca, CA);
  assert.equal(opts.checkServerIdentity('whatever-host', {}), undefined);
});

test('buildTlsOptions：skipHostnameVerify=false 时不覆盖 checkServerIdentity', () => {
  const opts = buildTlsOptions(conn({ skipHostnameVerify: false }), CA);
  assert.equal(opts.ca, CA);
  assert.equal(opts.checkServerIdentity, undefined);
});

test('buildTlsOptions：TLS 关闭时返回 undefined', () => {
  assert.equal(buildTlsOptions(conn({ tls: false }), CA), undefined);
});

test('buildRedisOptions：基础选项与有限重试', () => {
  const opts = buildRedisOptions(conn(), CA);
  assert.equal(opts.host, 'zh-redis-cluster-1.idc-dev.bitv-ex.com');
  assert.equal(opts.port, 7001);
  assert.equal(opts.password, 'secret');
  assert.equal(opts.tls.ca, CA);
  assert.equal(opts.connectTimeout, 5000);
  assert.equal(opts.maxRetriesPerRequest, 1);
  assert.equal(opts.lazyConnect, true);
  assert.equal(opts.retryStrategy(1), 200);
  assert.equal(opts.retryStrategy(2), 400);
  assert.equal(opts.retryStrategy(3), null);
});

test('buildRedisOptions：集群模式不带 db', () => {
  assert.equal(buildRedisOptions(conn({ cluster: true, db: 0 }), CA).db, undefined);
});

test('buildRedisOptions：单机模式带 db 且无密码时不传 password', () => {
  const opts = buildRedisOptions(conn({ cluster: false, db: 3, tls: false, password: '' }), undefined);
  assert.equal(opts.db, 3);
  assert.equal(opts.password, undefined);
  assert.equal(opts.tls, undefined);
});

test('parseClusterSlots：解析 slot 段、master 与 replica', () => {
  const topo = parseClusterSlots(SLOTS_SAMPLE);
  assert.equal(topo.length, 3);
  assert.deepEqual(topo[0], {
    start: 0,
    end: 5460,
    master: { host: '10.80.5.36', port: 7006, id: 'id36' },
    replicas: [{ host: '10.80.5.33', port: 7003, id: 'id33' }],
  });
  assert.deepEqual(topo[1].replicas, []);
});

test('findSlotOwner：边界与未覆盖返回值', () => {
  const topo = parseClusterSlots(SLOTS_SAMPLE);
  assert.deepEqual(findSlotOwner(topo, 0), { host: '10.80.5.36', port: 7006 });
  assert.deepEqual(findSlotOwner(topo, 5460), { host: '10.80.5.36', port: 7006 });
  assert.deepEqual(findSlotOwner(topo, 5461), { host: '10.80.5.34', port: 7004 });
  assert.deepEqual(findSlotOwner(topo, 16383), { host: '10.80.5.35', port: 7005 });
  assert.equal(findSlotOwner(topo, 16384), null);
  assert.equal(findSlotOwner([], 100), null);
});

test('keySlot：与 Redis CRC16 结果一致（含 hash tag）', () => {
  assert.equal(keySlot('foo'), 12182);
  assert.equal(keySlot('bar'), 5061);
  assert.equal(keySlot('123456789'), 12739);
  assert.equal(keySlot('{user1000}.following'), keySlot('user1000'));
  assert.equal(keySlot('pnl:netflow:20261125:190004228'), keySlot('pnl:netflow:20261125:190004228'));
});

test('explainTlsError：hostname 不匹配时提示勾选跳过 hostname 校验', () => {
  const msg = explainTlsError(
    "Hostname/IP does not match certificate's altnames: Host: zh-redis-cluster-1.idc-dev.bitv-ex.com. is not in the cert's altnames"
  );
  assert.match(msg, /跳过 hostname 校验/);
});

test('explainTlsError：证书链验证失败时提示检查 CA 证书路径', () => {
  const msg = explainTlsError('unable to verify the first certificate');
  assert.match(msg, /CA 证书/);
});

test('explainClusterFailure：TLS 层可达但集群刷新失败时提示密码与集群模式', () => {
  const msg = explainClusterFailure('Failed to refresh slots cache.');
  assert.match(msg, /密码/);
  assert.match(msg, /集群模式/);
  assert.match(msg, /跳过 hostname 校验/);
});

test('Focus 1 回归锚点：任何情况下都不设置 rejectUnauthorized=false', () => {
  for (const c of [conn(), conn({ skipHostnameVerify: false })]) {
    const opts = buildRedisOptions(c, CA);
    assert.equal('rejectUnauthorized' in opts, false);
    assert.equal('rejectUnauthorized' in (opts.tls || {}), false);
  }
});
