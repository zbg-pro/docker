const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const plist = require('../lib/plist');
const launchd = require('../lib/launchd');
const { defaultTasks } = require('../lib/config');

function makeEnv() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tasks-'));
  const configPath = path.join(dir, 'config.json');
  const logsDir = path.join(dir, 'logs');
  const launchAgentsDir = path.join(dir, 'agents');
  fs.mkdirSync(logsDir, { recursive: true });
  fs.mkdirSync(launchAgentsDir, { recursive: true });
  // 预置任务指向的目录/文件也放进临时环境
  const home = dir;
  fs.mkdirSync(path.join(home, 'consul'), { recursive: true });
  fs.mkdirSync(path.join(home, 'Documents', 'certs'), { recursive: true });
  const tasks = defaultTasks().map((t) => ({
    ...t,
    command: t.name === 'consul' ? ['/usr/local/bin/consul', 'agent'] : ['/usr/bin/rsync', '-a'],
    workingDirectory: t.name === 'consul' ? path.join(home, 'consul') : home,
    logOut: path.join(logsDir, t.name + '.log'),
    logErr: path.join(logsDir, t.name + '.log'),
  }));
  fs.writeFileSync(configPath, JSON.stringify({ tasks }));
  return { configPath, logsDir, launchAgentsDir };
}

function makeApi(env, execBehavior = {}) {
  const calls = [];
  const execFn = async (cmd) => {
    calls.push(cmd);
    const h = execBehavior[cmd];
    if (h === undefined) return { stdout: '', stderr: '' };
    if (h instanceof Error) throw h;
    return { stdout: h, stderr: '' };
  };
  const api = require('../lib/tasks').makeTasks({
    execFn,
    configPath: env.configPath,
    logsDir: env.logsDir,
    launchAgentsDir: env.launchAgentsDir,
    launchd: launchd.makeLaunchd(execFn),
  });
  return { api, calls };
}

test('list 返回任务与 plist 存在状态', async () => {
  const env = makeEnv();
  const { api } = makeApi(env);
  const list = await api.list();
  assert.strictEqual(list.length, 2);
  assert.strictEqual(list[0].plistExists, false);
});

test('add 用户脚本：写 plist、bootstrap、存配置', async () => {
  const env = makeEnv();
  const script = path.join(env.configPath, '..', 'hello.sh');
  fs.writeFileSync(script, 'echo hi\n');
  const { api, calls } = makeApi(env);
  const t = await api.add({ scriptPath: script, keepAlive: false });
  assert.strictEqual(t.name, 'hello');
  const plistFile = path.join(env.launchAgentsDir, 'com.vfund.autostart.hello.plist');
  assert.ok(fs.existsSync(plistFile));
  const saved = JSON.parse(fs.readFileSync(env.configPath, 'utf8'));
  assert.strictEqual(saved.tasks.length, 3);
  assert.ok(calls.some((c) => c.startsWith('launchctl bootstrap')));
  assert.ok(fs.readFileSync(plistFile, 'utf8').includes(script));
});

test('add 同名冲突抛错', async () => {
  const env = makeEnv();
  const same = env.configPath.replace('config.json', 'certs-sync.sh');
  fs.writeFileSync(same, ':\n');
  const { api } = makeApi(env);
  await assert.rejects(() => api.add({ scriptPath: same, keepAlive: false }), /同名|已存在/);
});

test('add 脚本不存在抛错', async () => {
  const env = makeEnv();
  const { api } = makeApi(env);
  await assert.rejects(() => api.add({ scriptPath: '/no/such/x.sh', keepAlive: false }), /不存在/);
});

test('remove 禁止删除内置任务', async () => {
  const env = makeEnv();
  const { api } = makeApi(env);
  await assert.rejects(() => api.remove('consul'), /内置/);
});

test('remove 用户任务：bootout + 删 plist + 删配置', async () => {
  const env = makeEnv();
  const script = path.join(path.dirname(env.configPath), 'hi.sh');
  fs.writeFileSync(script, ':\n');
  const { api } = makeApi(env);
  await api.add({ scriptPath: script, keepAlive: false });
  await api.remove('hi');
  assert.strictEqual(JSON.parse(fs.readFileSync(env.configPath, 'utf8')).tasks.length, 2);
  assert.ok(!fs.existsSync(path.join(env.launchAgentsDir, 'com.vfund.autostart.hi.plist')));
});

test('toggle 禁用即 bootout，启用即写 plist + bootstrap', async () => {
  const env = makeEnv();
  const script = path.join(path.dirname(env.configPath), 't2.sh');
  fs.writeFileSync(script, ':\n');
  const { api, calls } = makeApi(env);
  await api.add({ scriptPath: script, keepAlive: false });
  await api.toggle('t2', false);
  assert.ok(calls.some((c) => c.startsWith('launchctl bootout')));
  const saved = JSON.parse(fs.readFileSync(env.configPath, 'utf8'));
  assert.strictEqual(saved.tasks.find((t) => t.name === 't2').enabled, false);
  await api.toggle('t2', true);
  assert.ok(calls.some((c) => c.startsWith('launchctl bootstrap')));
});

test('runNow 调 kickstart', async () => {
  const env = makeEnv();
  const { api, calls } = makeApi(env);
  await api.runNow('certs-sync');
  assert.ok(calls.some((c) => c === 'launchctl kickstart gui/$(id -u)/com.vfund.autostart.certs-sync'));
});

test('getLog 返回文件尾部', async () => {
  const env = makeEnv();
  fs.writeFileSync(path.join(env.logsDir, 'certs-sync.log'), Array.from({ length: 120 }, (_, i) => 'l' + i).join('\n'));
  const { api } = makeApi(env);
  const tail = await api.getLog('certs-sync', 50);
  assert.ok(tail.includes('l119'));
  assert.ok(!tail.includes('l50\n'));
});

test('getLog 任务不存在返回提示而不是抛错', async () => {
  const env = makeEnv();
  const { api } = makeApi(env);
  const text = await api.getLog('not-exist');
  assert.strictEqual(typeof text, 'string');
  assert.ok(text.includes('任务已删除'));
});

test('getLog 优先读 viewLog', async () => {
  const env = makeEnv();
  const cfg = JSON.parse(fs.readFileSync(env.configPath, 'utf8'));
  const t = cfg.tasks.find((t) => t.name === 'certs-sync');
  t.viewLog = path.join(env.logsDir, 'certs-view.log');
  fs.writeFileSync(env.configPath, JSON.stringify(cfg));
  fs.writeFileSync(t.viewLog, 'VIEW-LOG-CONTENT\n');
  const { api } = makeApi(env);
  assert.ok((await api.getLog('certs-sync')).includes('VIEW-LOG-CONTENT'));
});

test('syncOnStartup 重建缺失 plist 并加载 enabled 任务', async () => {
  const env = makeEnv();
  const { api, calls } = makeApi(env);
  await api.syncOnStartup();
  assert.ok(fs.existsSync(path.join(env.launchAgentsDir, 'com.vfund.autostart.consul.plist')));
  assert.ok(calls.some((c) => c.startsWith('launchctl bootstrap') && c.includes('consul')));
});
