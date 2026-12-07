const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

const { createAudit } = require('../lib/audit');

async function tmpAuditPath() {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'rweb-audit-'));
  return path.join(dir, 'nested', 'audit.log');
}

test('record 追加一行合法 JSONL，含时间与全部字段', async () => {
  const file = await tmpAuditPath();
  const audit = createAudit(file);
  await audit.record({
    connId: 'c1',
    connName: '测试集群',
    key: 'pnl:seen:B1',
    command: 'unlink',
    args: { op: 'unlink' },
    oldValue: { type: 'string', value: { text: '1' } },
  });

  const lines = (await fs.readFile(file, 'utf8')).trim().split('\n');
  assert.equal(lines.length, 1);
  const row = JSON.parse(lines[0]);
  assert.match(row.time, /^\d{4}-\d{2}-\d{2}T/);
  assert.equal(row.connName, '测试集群');
  assert.equal(row.key, 'pnl:seen:B1');
  assert.equal(row.command, 'unlink');
});

test('连续两次 record 追加不覆盖', async () => {
  const file = await tmpAuditPath();
  const audit = createAudit(file);
  await audit.record({ key: 'a', command: 'setString' });
  await audit.record({ key: 'b', command: 'unlink' });

  const lines = (await fs.readFile(file, 'utf8')).trim().split('\n');
  assert.equal(lines.length, 2);
  assert.equal(JSON.parse(lines[1]).key, 'b');
});

test('目录不可写时 record 抛错', async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'rweb-audit-'));
  const blocker = path.join(dir, 'blocker');
  await fs.writeFile(blocker, 'x'); // 用普通文件占住目录位置
  const audit = createAudit(path.join(blocker, 'audit.log'));
  await assert.rejects(() => audit.record({ key: 'a' }), /ENOTDIR|EEXIST/);
});
