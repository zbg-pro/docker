const { test } = require('node:test');
const assert = require('node:assert/strict');

const { createScanner } = require('../lib/scanner');

// 假客户端：cursor 序列固定，按节点返回预设批次
function fakeClient(batches) {
  let call = 0;
  return {
    calls: () => call,
    async scan(cursor, _match, _pattern, _countKw, _count) {
      const batch = batches[Math.min(call, batches.length - 1)];
      call += 1;
      return batch;
    },
  };
}

function nodes(...ports) {
  return ports.map((port) => ({ host: '10.0.0.1', port }));
}

test('3 节点多批：页内循环扫描直到节点扫完，聚合正确且 done', async () => {
  const scanner = createScanner();
  const ns = nodes(7001, 7002, 7003);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '' });

  const clients = [
    { node: ns[0], client: fakeClient([['17', [Buffer.from('a1'), Buffer.from('a2')]], ['0', [Buffer.from('a3')]]]) },
    { node: ns[1], client: fakeClient([['23', [Buffer.from('b1')]], ['0', [Buffer.from('b2')]]]) },
    { node: ns[2], client: fakeClient([['5', [Buffer.from('c1')]], ['0', []]]) },
  ];

  const p1 = await scanner.page(sessionId, { clients, count: 50, connId: undefined });
  assert.deepEqual(p1.keys.sort(), ['a1', 'a2', 'a3', 'b1', 'b2', 'c1']);
  assert.equal(p1.done, true);
  assert.deepEqual(p1.errors, []);
});

test('页内循环：稀疏 pattern 前几轮为空也能继续扫描到结果', async () => {
  const scanner = createScanner();
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: 'pnl:netflow:*', connId: 'c1' });
  let round = 0;
  const client = {
    async scan() {
      round += 1;
      if (round === 1) return ['1', []];
      if (round === 2) return ['2', []];
      if (round === 3) return ['3', []];
      if (round === 4) return ['4', [Buffer.from('pnl:netflow:20261130:1')]];
      return ['0', []];
    },
  };
  const p = await scanner.page(sessionId, {
    clients: [{ node: ns[0], client }],
    count: 5,
    connId: 'c1',
    maxRounds: 10,
  });
  assert.deepEqual(p.keys, ['pnl:netflow:20261130:1']);
  assert.equal(p.done, true);
  assert.ok(p.scannedRounds >= 4);
});

test('页内循环：凑满 count 即停止，不扫完节点', async () => {
  const scanner = createScanner();
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '', connId: 'c1' });
  const client = {
    async scan(_cursor) {
      return ['99', [Buffer.from('k1'), Buffer.from('k2')]];
    },
  };
  const p = await scanner.page(sessionId, {
    clients: [{ node: ns[0], client }],
    count: 2,
    connId: 'c1',
    maxRounds: 10,
  });
  assert.deepEqual(p.keys, ['k1', 'k2']);
  assert.equal(p.done, false);
  assert.equal(p.scannedRounds, 1);
});

test('页内循环：预算耗尽时返回已找到结果且 done:false', async () => {
  const scanner = createScanner();
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '', connId: 'c1' });
  let round = 0;
  const client = {
    async scan() {
      round += 1;
      return [String(round), []];
    },
  };
  const p = await scanner.page(sessionId, {
    clients: [{ node: ns[0], client }],
    count: 50,
    connId: 'c1',
    maxRounds: 3,
  });
  assert.deepEqual(p.keys, []);
  assert.equal(p.done, false);
  assert.equal(p.scannedRounds, 3);
});

test('同一 key 在多节点或跨批次返回时去重', async () => {
  const scanner = createScanner();
  const ns = nodes(7001, 7002);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '' });

  const clients = [
    { node: ns[0], client: fakeClient([['9', [Buffer.from('dup'), Buffer.from('x')]], ['0', [Buffer.from('x')]]]) },
    { node: ns[1], client: fakeClient([['0', [Buffer.from('dup'), Buffer.from('y')]]]) },
  ];

  const p1 = await scanner.page(sessionId, { clients, count: 50, connId: undefined });
  assert.deepEqual(p1.keys.sort(), ['dup', 'x', 'y']);
  assert.equal(p1.done, true);
});

test('单节点报错时记录 errors，其余节点结果仍返回', async () => {
  const scanner = createScanner();
  const ns = nodes(7001, 7002);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '' });
  const broken = {
    async scan() {
      throw new Error('ECONNREFUSED 10.0.0.1:7002');
    },
  };
  const clients = [
    { node: ns[0], client: fakeClient([['0', [Buffer.from('ok1')]]]) },
    { node: ns[1], client: broken },
  ];

  const p1 = await scanner.page(sessionId, { clients, count: 50 });
  assert.deepEqual(p1.keys, ['ok1']);
  assert.equal(p1.errors.length, 1);
  assert.match(p1.errors[0].message, /ECONNREFUSED/);
  assert.equal(p1.done, true);
});

test('节点 client 为 null 时记入 errors', async () => {
  const scanner = createScanner();
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '' });

  const p1 = await scanner.page(sessionId, { clients: [{ node: ns[0], client: null }], count: 50 });
  assert.equal(p1.errors.length, 1);
  assert.match(p1.errors[0].message, /不可达|未建立连接/);
});

test('会话过期后 page 抛 404 中文提示', async () => {
  let clock = 1000;
  const scanner = createScanner({ now: () => clock });
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '' });

  clock += 11 * 60 * 1000;
  await assert.rejects(
    scanner.page(sessionId, { clients: [{ node: ns[0], client: fakeClient([['0', []]]) }], count: 50 }),
    (err) => err.status === 404 && /过期/.test(err.message)
  );
});

test('pattern 透传给每个节点的 SCAN', async () => {
  const scanner = createScanner();
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: 'pnl:*' });
  const seen = [];
  const client = {
    async scan(_cursor, _matchKw, pattern, _countKw, _count) {
      seen.push(pattern);
      return ['0', []];
    },
  };
  await scanner.page(sessionId, { clients: [{ node: ns[0], client }], count: 50 });
  assert.deepEqual(seen, ['pnl:*']);
});

test('I3：会话与当前节点集合不一致时抛 409', async () => {
  const scanner = createScanner();
  const ns = nodes(7001, 7002);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '', connId: 'c1' });
  await assert.rejects(
    () => scanner.page(sessionId, { clients: [{ node: ns[0], client: fakeClient([['0', []]]) }], count: 50, connId: 'c1' }),
    (err) => err.status === 409 && /会话|拓扑/.test(err.message)
  );
});

test('I3：会话不属于当前连接时抛 409', async () => {
  const scanner = createScanner();
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '', connId: 'c1' });
  await assert.rejects(
    () => scanner.page(sessionId, { clients: [{ node: ns[0], client: fakeClient([['0', []]]) }], count: 50, connId: 'c2' }),
    (err) => err.status === 409
  );
});

test('I5：同一 connId 重复 start 会替换旧会话，旧 sessionId 失效', async () => {
  const scanner = createScanner();
  const ns = nodes(7001);
  const first = scanner.start({ nodes: ns, pattern: '', connId: 'c1' }).sessionId;
  const second = scanner.start({ nodes: ns, pattern: '', connId: 'c1' }).sessionId;
  assert.notEqual(first, second);
  await assert.rejects(
    () => scanner.page(first, { clients: [{ node: ns[0], client: fakeClient([['0', []]]) }], count: 50, connId: 'c1' }),
    (err) => err.status === 404
  );
});

test('I5：seen 超过上限后停止去重并标记 dedupeLimited', async () => {
  const scanner = createScanner({ seenLimit: 2 });
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: '', connId: 'c1' });
  const page = await scanner.page(sessionId, {
    clients: [{ node: ns[0], client: fakeClient([['0', [Buffer.from('a'), Buffer.from('b'), Buffer.from('c')]]]) }],
    count: 50,
    connId: 'c1',
  });
  assert.equal(page.dedupeLimited, true);
  assert.deepEqual(page.keys.sort(), ['a', 'b', 'c']);
});

test('大 COUNT 单轮命中过多时用 pending 队列分页，不丢 key', async () => {
  const scanner = createScanner();
  const ns = nodes(7001);
  const { sessionId } = scanner.start({ nodes: ns, pattern: 'pnl:netflow:*', connId: 'c1' });
  let call = 0;
  const client = {
    async scan() {
      call += 1;
      // 第一轮一次性返回 10 个匹配（模拟 COUNT=5000 的实际行为），之后扫完
      if (call === 1) {
        return ['7', Array.from({ length: 10 }, (_, i) => Buffer.from(`k${i}`))];
      }
      return ['0', []];
    },
  };
  const clients = [{ node: ns[0], client }];

  const p1 = await scanner.page(sessionId, { clients, count: 3, connId: 'c1', maxRounds: 10, scanCount: 5000 });
  assert.deepEqual(p1.keys, ['k0', 'k1', 'k2']);
  assert.equal(p1.done, false);

  const p2 = await scanner.page(sessionId, { clients, count: 3, connId: 'c1', maxRounds: 10, scanCount: 5000 });
  assert.deepEqual(p2.keys, ['k3', 'k4', 'k5']);

  const p3 = await scanner.page(sessionId, { clients, count: 3, connId: 'c1', maxRounds: 10, scanCount: 5000 });
  assert.deepEqual(p3.keys, ['k6', 'k7', 'k8']);

  const p4 = await scanner.page(sessionId, { clients, count: 3, connId: 'c1', maxRounds: 10, scanCount: 5000 });
  assert.deepEqual(p4.keys, ['k9']);
  // 节点已扫完 + pending 清空 → done
  assert.equal(p4.done, true);
});
