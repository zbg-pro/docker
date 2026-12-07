const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const config = require('../lib/config');
const paths = require('../lib/paths');

function tmpFile() {
  return path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'cfg-')), 'config.json');
}

test('loadConfig 文件不存在时写入默认预置任务', () => {
  const file = tmpFile();
  const cfg = config.loadConfig(file);
  assert.strictEqual(cfg.tasks.length, 2);
  assert.strictEqual(cfg.tasks[0].name, 'consul');
  assert.strictEqual(cfg.tasks[0].preset, true);
  assert.strictEqual(cfg.tasks[0].command[0], '/bin/bash');
  assert.ok(cfg.tasks[0].command[1].endsWith('/consul/start.sh'));
  assert.ok(cfg.tasks[0].workingDirectory.endsWith('/consul'));
  assert.strictEqual(cfg.tasks[1].name, 'certs-sync');
  assert.ok(cfg.tasks[1].command[0].endsWith('/rsync'));
  assert.strictEqual(JSON.parse(fs.readFileSync(file, 'utf8')).tasks.length, 2);
});

test('loadConfig 读取已有文件', () => {
  const file = tmpFile();
  config.saveConfig(file, { tasks: [{ name: 'x', command: ['a'], preset: false, enabled: false, keepAlive: false, workingDirectory: '/', logOut: '/l', logErr: '/l' }] });
  assert.strictEqual(config.loadConfig(file).tasks[0].name, 'x');
});

test('defaultTasks consul 工作目录为 ~/consul', () => {
  const t = config.defaultTasks().find((t) => t.name === 'consul');
  assert.ok(t.workingDirectory.endsWith('/consul'));
  assert.strictEqual(t.logOut, paths.logPath('consul'));
  assert.ok(t.viewLog.endsWith('/consul/consul.log'));
});

test('defaultTasks certs-sync rsync 带 -v', () => {
  const t = config.defaultTasks().find((t) => t.name === 'certs-sync');
  assert.ok(t.command.includes('-av'));
});

test('plistPath 文件名带前缀', () => {
  assert.strictEqual(path.basename(paths.plistPath('x')), 'com.vfund.autostart.x.plist');
});
