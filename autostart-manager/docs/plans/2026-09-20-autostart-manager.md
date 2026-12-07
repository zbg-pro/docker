# autostart-manager 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Electron 管理器 .app，界面添加 sh 脚本即注册 macOS launchd 开机自启，内置 consul 与 certs-sync 两个预置任务。

**Architecture:** 工具只负责生成/管理 `~/Library/LaunchAgents/com.vfund.autostart.<name>.plist` 并调用 launchctl，开机实际执行由系统 launchd 完成，工具不常驻。业务逻辑在 `lib/`（纯 Node，可测），Electron 层仅做窗口 + IPC。

**Tech Stack:** Electron ^41.7.1 + electron-builder ^26.15.3（对齐 ebook-reader），Node 20 内置 `node:test`，零运行时依赖。

**Spec:** `autostart-manager/docs/2026-09-20-design.md`

## Global Constraints

- plist Label 统一前缀：`com.vfund.autostart.<name>`
- 所有 plist 必含：`RunAtLoad=true`、`EnvironmentVariables.PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`、`StandardOutPath`、`StandardErrorPath`
- 用户脚本以 `[/bin/bash, <scriptPath>]` 执行；任务 `command` 统一为数组
- 内置任务（`preset: true`）可禁用/编辑、不可删除
- 配置：`~/Library/Application Support/autostart-manager/config.json`；日志：`~/Library/Logs/autostart-manager/<name>.log`
- 界面全中文，添加脚本流程 = 系统文件选择框选文件 → 保存并启用，两步
- 测试命令：`npm test`（`node --test test/`），无新增第三方依赖
- 代码注释用中文，不写 README 以外的说明文档

---

### Task 1: 项目脚手架 + 可运行空窗口

**Files:**
- Create: `autostart-manager/package.json`
- Create: `autostart-manager/main.js`
- Create: `autostart-manager/preload.js`
- Create: `autostart-manager/renderer/index.html`

**Interfaces:**
- Produces: `main.js` 中 `createWindow()` 模式与 `preload.js` 的 `window.api` 空壳，后续任务在其上注册 IPC

- [ ] **Step 1: git init + package.json**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && git init
```

`package.json`：

```json
{
  "name": "autostart-manager",
  "version": "1.0.0",
  "description": "macOS 开机自启动管家 - 界面添加 sh 脚本即注册 launchd 开机运行",
  "main": "main.js",
  "author": "zhangling",
  "license": "ISC",
  "scripts": {
    "start": "electron .",
    "test": "node --test test/",
    "dist": "electron-builder --mac",
    "pack": "electron-builder --dir"
  },
  "devDependencies": {
    "electron": "^41.7.1",
    "electron-builder": "^26.15.3"
  },
  "build": {
    "appId": "com.vfund.autostart.manager",
    "productName": "开机自启动管家",
    "files": [
      "main.js",
      "preload.js",
      "renderer/**/*",
      "lib/**/*"
    ],
    "mac": {
      "category": "public.app-category.utilities",
      "target": ["dmg", "zip"],
      "identity": null
    },
    "dmg": {
      "title": "开机自启动管家",
      "window": { "width": 540, "height": 380 }
    }
  }
}
```

- [ ] **Step 2: 安装依赖**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && npm install
```

- [ ] **Step 3: main.js 最小窗口**

```js
const { app, BrowserWindow } = require('electron');

function createWindow() {
  const win = new BrowserWindow({
    width: 780,
    height: 600,
    title: '开机自启动管家',
    webPreferences: { preload: require('path').join(__dirname, 'preload.js') },
  });
  win.loadFile(require('path').join(__dirname, 'renderer', 'index.html'));
}

app.whenReady().then(createWindow);
app.on('window-all-closed', () => app.quit());
```

- [ ] **Step 4: preload.js 空壳**

```js
const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('api', {});
```

- [ ] **Step 5: renderer/index.html 占位**

```html
<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><title>开机自启动管家</title></head>
<body><h1>开机自启动管家</h1></body>
</html>
```

- [ ] **Step 6: 验证**

Run: `npm start`
Expected: 弹出标题「开机自启动管家」的空窗口，手动关闭

---

### Task 2: lib/paths.js + lib/plist.js（plist 生成，纯函数）

**Files:**
- Create: `autostart-manager/lib/paths.js`
- Create: `autostart-manager/lib/plist.js`
- Test: `autostart-manager/test/plist.test.js`

**Interfaces:**
- Produces: `paths.plistPath(name)` / `paths.logPath(name)` / `paths.configPath` / `paths.logsDir` / `paths.configDir` / `paths.launchAgentsDir`
- Produces: `plist.LABEL_PREFIX`、`plist.labelFor(name) -> string`、`plist.buildPlist(task) -> string`（task 含 `name/command/workingDirectory/logOut/logErr/keepAlive`）

- [ ] **Step 1: 写失败测试** `test/plist.test.js`

```js
const test = require('node:test');
const assert = require('node:assert');
const plist = require('../lib/plist');
const paths = require('../lib/paths');

test('labelFor 拼接前缀', () => {
  assert.strictEqual(plist.labelFor('consul'), 'com.vfund.autostart.consul');
});

test('buildPlist 含 RunAtLoad 与 PATH 注入', () => {
  const xml = plist.buildPlist({
    name: 'demo',
    command: ['/bin/bash', '/tmp/demo.sh'],
    workingDirectory: '/tmp',
    logOut: paths.logPath('demo'),
    logErr: paths.logPath('demo'),
    keepAlive: false,
  });
  assert.ok(xml.includes('<key>Label</key>'));
  assert.ok(xml.includes(`<string>${plist.labelFor('demo')}</string>`));
  assert.ok(xml.includes('<key>RunAtLoad</key>\n  <true/>'));
  assert.ok(xml.includes('<key>KeepAlive</key>\n  <false/>'));
  assert.ok(xml.includes('/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'));
  assert.ok(xml.includes('<string>/bin/bash</string>'));
  assert.ok(xml.includes('<string>/tmp/demo.sh</string>'));
});

test('keepAlive=true 时输出 true', () => {
  const xml = plist.buildPlist({
    name: 'demo', command: ['x'], workingDirectory: '/tmp',
    logOut: '/tmp/a.log', logErr: '/tmp/a.log', keepAlive: true,
  });
  assert.ok(xml.includes('<key>KeepAlive</key>\n  <true/>'));
});

test('特殊字符转义', () => {
  const xml = plist.buildPlist({
    name: 'a&b<c', command: ['/bin/bash', '/x&y.sh'], workingDirectory: '/tmp',
    logOut: '/tmp/l.log', logErr: '/tmp/l.log', keepAlive: false,
  });
  assert.ok(xml.includes('a&amp;b&lt;c'));
});

test('plutil 能校验生成的 plist（实机）', async () => {
  const { execSync } = require('node:child_process');
  const os = require('node:os');
  const fs = require('node:fs');
  const tmp = fs.mkdtempSync(require('node:path').join(os.tmpdir(), 'plist-'));
  const file = require('node:path').join(tmp, 't.plist');
  fs.writeFileSync(file, plist.buildPlist({
    name: 't', command: ['/bin/echo', 'hi'], workingDirectory: '/tmp',
    logOut: '/tmp/t.log', logErr: '/tmp/t.log', keepAlive: false,
  }));
  execSync(`plutil -lint "${file}"`);
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm test`
Expected: FAIL（`Cannot find module '../lib/plist'`）

- [ ] **Step 3: 实现 lib/paths.js**

```js
const os = require('node:os');
const path = require('node:path');

const home = os.homedir();
const appSupport = path.join(home, 'Library', 'Application Support', 'autostart-manager');

module.exports = {
  home,
  launchAgentsDir: path.join(home, 'Library', 'LaunchAgents'),
  plistPath: (name) => path.join(home, 'Library', 'LaunchAgents', `com.vfund.autostart.${name}.plist`),
  configDir: appSupport,
  configPath: path.join(appSupport, 'config.json'),
  logsDir: path.join(home, 'Library', 'Logs', 'autostart-manager'),
  logPath: (name) => path.join(home, 'Library', 'Logs', 'autostart-manager', `${name}.log`),
};
```

- [ ] **Step 4: 实现 lib/plist.js**

```js
const LABEL_PREFIX = 'com.vfund.autostart.';
const LAUNCHD_PATH = '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin';

const labelFor = (name) => LABEL_PREFIX + name;

function escapeXml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;',
  }[c]));
}

function buildPlist(task) {
  const args = task.command.map((a) => `    <string>${escapeXml(a)}</string>`).join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${escapeXml(labelFor(task.name))}</string>
  <key>ProgramArguments</key>
  <array>
${args}
  </array>
  <key>WorkingDirectory</key>
  <string>${escapeXml(task.workingDirectory)}</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <${task.keepAlive}/>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>${LAUNCHD_PATH}</string>
  </dict>
  <key>StandardOutPath</key>
  <string>${escapeXml(task.logOut)}</string>
  <key>StandardErrorPath</key>
  <string>${escapeXml(task.logErr)}</string>
</dict>
</plist>
`;
}

module.exports = { LABEL_PREFIX, labelFor, buildPlist };
```

- [ ] **Step 5: 跑测试确认通过**

Run: `npm test`
Expected: 5 个测试全部 PASS（含 plutil -lint 实机校验）

- [ ] **Step 6: Commit**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && git add lib/ test/ package.json package-lock.json main.js preload.js renderer/ && git commit -m "feat: plist 生成与路径常量"
```

---

### Task 3: lib/config.js（配置读写 + 预置任务）

**Files:**
- Create: `autostart-manager/lib/config.js`
- Test: `autostart-manager/test/config.test.js`

**Interfaces:**
- Consumes: `paths.configPath`
- Produces: `config.defaultTasks() -> task[]`（consul + certs-sync，路径基于当前用户动态生成）、`config.loadConfig(file) -> {tasks:[]}`（文件不存在时自动写入默认值）、`config.saveConfig(file, cfg)`

- [ ] **Step 1: 写失败测试** `test/config.test.js`

```js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const config = require('../lib/config');

function tmpFile() {
  return path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'cfg-')), 'config.json');
}

test('loadConfig 文件不存在时写入默认预置任务', () => {
  const file = tmpFile();
  const cfg = config.loadConfig(file);
  assert.strictEqual(cfg.tasks.length, 2);
  assert.strictEqual(cfg.tasks[0].name, 'consul');
  assert.strictEqual(cfg.tasks[0].preset, true);
  assert.ok(cfg.tasks[0].command[0].endsWith('/consul'));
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
  assert.strictEqual(t.logOut, t.workingDirectory + '/consul.log');
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm test`
Expected: 新增 3 个 FAIL（`Cannot find module '../lib/config'`）

- [ ] **Step 3: 实现 lib/config.js**

```js
const fs = require('node:fs');
const path = require('node:path');
const paths = require('./paths');

// 内置预置任务：可禁用/编辑，不可删除
function defaultTasks() {
  const home = paths.home;
  const consulDir = path.join(home, 'consul');
  return [
    {
      name: 'consul',
      label: 'Consul 服务注册中心',
      preset: true,
      enabled: true,
      keepAlive: false,
      scriptPath: null,
      command: ['/usr/local/bin/consul', 'agent', '-server', '-ui',
        '-bootstrap-expect=1', '-client=0.0.0.0', '-bind=127.0.0.1',
        '-data-dir=data', '-config-dir=config', '-node=my-mac-consul'],
      workingDirectory: consulDir,
      logOut: path.join(consulDir, 'consul.log'),
      logErr: path.join(consulDir, 'consul.log'),
    },
    {
      name: 'certs-sync',
      label: '证书同步 /tmp/certs',
      preset: true,
      enabled: true,
      keepAlive: false,
      scriptPath: null,
      command: ['/usr/bin/rsync', '-a', '--delete',
        path.join(home, 'Documents', 'certs') + '/', '/tmp/certs/'],
      workingDirectory: home,
      logOut: paths.logPath('certs-sync'),
      logErr: paths.logPath('certs-sync'),
    },
  ];
}

function loadConfig(file = paths.configPath) {
  if (fs.existsSync(file)) {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  }
  const cfg = { tasks: defaultTasks() };
  saveConfig(file, cfg);
  return cfg;
}

function saveConfig(file = paths.configPath, cfg = { tasks: [] }) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(cfg, null, 2));
}

module.exports = { defaultTasks, loadConfig, saveConfig };
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm test`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && git add lib/config.js test/config.test.js && git commit -m "feat: 配置读写与预置任务"
```

---

### Task 4: lib/launchd.js（launchctl 封装，exec 可注入）

**Files:**
- Create: `autostart-manager/lib/launchd.js`
- Test: `autostart-manager/test/launchd.test.js`

**Interfaces:**
- Produces: `launchd.makeLaunchd(execFn) -> {bootstrap(plistPath), bootout(label), kickstart(label), status(label) -> {loaded,pid,lastExit}, lint(plistPath)}`；默认导出 `launchd` 为注入真实 `child_process.exec` 的实例。`execFn` 签名同 `util.promisify(exec)`：`async (cmd) -> {stdout, stderr}`，失败 reject(e)。`bootout` 对「未加载」错误静默。

- [ ] **Step 1: 写失败测试** `test/launchd.test.js`

```js
const test = require('node:test');
const assert = require('node:assert');
const launchd = require('../lib/launchd');

function fakeExec(commands) {
  const calls = [];
  const fn = async (cmd) => {
    calls.push(cmd);
    const h = commands[cmd];
    if (h === undefined) return { stdout: '', stderr: '' };
    if (h instanceof Error) throw h;
    return { stdout: h, stderr: '' };
  };
  fn.calls = calls;
  return fn;
}

test('bootstrap 拼接 gui 域与 plist 路径', async () => {
  const ex = fakeExec({});
  const l = launchd.makeLaunchd(ex);
  await l.bootstrap('/Users/x/Library/LaunchAgents/a.plist');
  assert.match(ex.calls[0], /^launchctl bootstrap gui\/\$\(id -u\) ".*a\.plist"$/);
});

test('bootout 未加载时静默', async () => {
  const ex = fakeExec({ 'launchctl bootout gui/$(id -u)/com.vfund.autostart.a': new Error('5: No such process') });
  const l = launchd.makeLaunchd(ex);
  await l.bootout('com.vfund.autostart.a');
});

test('status 解析 pid 与 last exit code', async () => {
  const out = `"com.vfund.autostart.consul" {
  state = running
  pid = 1234
  last exit code = 0
}`;
  const ex = fakeExec({ 'launchctl print gui/$(id -u)/com.vfund.autostart.consul': out });
  const l = launchd.makeLaunchd(ex);
  const s = await l.status('com.vfund.autostart.consul');
  assert.deepStrictEqual(s, { loaded: true, pid: 1234, lastExit: '0' });
});

test('status 未加载返回 loaded=false', async () => {
  const ex = fakeExec({ 'launchctl print gui/$(id -u)/x.y': new Error('Could not find service') });
  const l = launchd.makeLaunchd(ex);
  assert.deepStrictEqual(await l.status('x.y'), { loaded: false, pid: null, lastExit: null });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm test`
Expected: 新增 4 个 FAIL

- [ ] **Step 3: 实现 lib/launchd.js**

```js
const { exec } = require('node:child_process');
const { promisify } = require('node:util');

// launchctl 封装：全部走用户 gui 域，无需 sudo
function makeLaunchd(execFn = promisify(exec)) {
  // shell 里展开 $(id -u)，避免 Node 侧额外取 uid
  const gui = (suffix) => `launchctl ${suffix}`;

  async function bootstrap(plistPath) {
    await execFn(gui(`bootstrap gui/$(id -u) "${plistPath}"`));
  }

  async function bootout(label) {
    try {
      await execFn(gui(`bootout gui/$(id -u)/${label}`));
    } catch (e) {
      // 任务未加载时 bootout 报错属正常，静默
    }
  }

  async function kickstart(label) {
    await execFn(gui(`kickstart gui/$(id -u)/${label}`));
  }

  async function status(label) {
    try {
      const { stdout } = await execFn(gui(`print gui/$(id -u)/${label}`));
      const pid = /pid\s*=\s*(\d+)/.exec(stdout);
      const lastExit = /last exit code\s*=\s*(\S+)/.exec(stdout);
      return { loaded: true, pid: pid ? Number(pid[1]) : null, lastExit: lastExit ? lastExit[1] : null };
    } catch {
      return { loaded: false, pid: null, lastExit: null };
    }
  }

  async function lint(plistPath) {
    await execFn(`plutil -lint "${plistPath}"`);
  }

  return { bootstrap, bootout, kickstart, status, lint };
}

module.exports = makeLaunchd();
module.exports.makeLaunchd = makeLaunchd;
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm test`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && git add lib/launchd.js test/launchd.test.js && git commit -m "feat: launchctl 命令封装"
```

---

### Task 5: lib/tasks.js（任务业务层）

**Files:**
- Create: `autostart-manager/lib/tasks.js`
- Test: `autostart-manager/test/tasks.test.js`

**Interfaces:**
- Consumes: `plist.buildPlist/labelFor`、`paths.*`、`config.loadConfig/saveConfig`、`launchd.makeLaunchd(execFn)`
- Produces: `tasks.makeTasks(deps) -> api`，deps 全部可注入（`execFn, configPath, logsDir, launchAgentsDir, fsLike`，缺省用真实实现）。api 方法：
  - `list() -> [{...task, label_name, loaded, pid, lastExit, plistExists}]`
  - `add({name, scriptPath, keepAlive}) -> task`（同名冲突/脚本不存在抛错）
  - `remove(name)`（preset 抛错）
  - `toggle(name, enabled)`
  - `runNow(name)`
  - `getLog(name, lines=50) -> string`
  - `syncOnStartup()`（plist 缺失则重建；enabled 且未加载则 bootstrap）
  - `chooseScript` 不在此层（Electron dialog 属主进程）

- [ ] **Step 1: 写失败测试** `test/tasks.test.js`

```js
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
  const { api } = makeApi(env);
  await assert.rejects(() => api.add({ scriptPath: env.configPath.replace('config.json', 'certs-sync.sh'), keepAlive: false }), /同名|已存在/);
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

test('syncOnStartup 重建缺失 plist 并加载 enabled 任务', async () => {
  const env = makeEnv();
  const { api, calls } = makeApi(env);
  await api.syncOnStartup();
  assert.ok(fs.existsSync(path.join(env.launchAgentsDir, 'com.vfund.autostart.consul.plist')));
  assert.ok(calls.some((c) => c.startsWith('launchctl bootstrap') && c.includes('consul')));
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm test`
Expected: 新增 10 个 FAIL（`Cannot find module '../lib/tasks'`）

- [ ] **Step 3: 实现 lib/tasks.js**

```js
const fs = require('node:fs');
const path = require('node:path');
const plist = require('./plist');
const paths = require('./paths');
const launchdMod = require('./launchd');
const configMod = require('./config');

const NAME_RE = /^[A-Za-z0-9_-]+$/;

function makeTasks(deps = {}) {
  const {
    execFn,
    configPath = paths.configPath,
    logsDir = paths.logsDir,
    launchAgentsDir = paths.launchAgentsDir,
    launchd = launchdMod.makeLaunchd(execFn),
  } = deps;

  const plistFile = (name) => path.join(launchAgentsDir, `${plist.LABEL_PREFIX}${name}.plist`);
  const logFile = (task) => task.logOut || paths.logPath(task.name);

  function readTasks() {
    return configMod.loadConfig(configPath).tasks;
  }

  function writeTasks(tasks) {
    configMod.saveConfig(configPath, { tasks });
  }

  function ensureDirs() {
    fs.mkdirSync(launchAgentsDir, { recursive: true });
    fs.mkdirSync(logsDir, { recursive: true });
  }

  function writePlist(task) {
    ensureDirs();
    const file = plistFile(task.name);
    fs.writeFileSync(file, plist.buildPlist(task));
    return file;
  }

  function find(name) {
    const t = readTasks().find((t) => t.name === name);
    if (!t) throw new Error(`任务不存在: ${name}`);
    return t;
  }

  // 启用任务：确保 plist 最新并注册到 launchd
  async function enable(task) {
    writePlist(task);
    await launchd.bootout(plist.labelFor(task.name));
    await launchd.bootstrap(plistFile(task.name));
  }

  async function disable(task) {
    await launchd.bootout(plist.labelFor(task.name));
  }

  async function list() {
    const tasks = readTasks();
    return Promise.all(tasks.map(async (t) => {
      const s = await launchd.status(plist.labelFor(t.name));
      return { ...t, plistExists: fs.existsSync(plistFile(t.name)), ...s };
    }));
  }

  async function add({ name, scriptPath, keepAlive = false }) {
    if (!fs.existsSync(scriptPath)) throw new Error(`脚本不存在: ${scriptPath}`);
    const base = path.basename(scriptPath).replace(/\.sh$/i, '');
    if (!NAME_RE.test(base)) throw new Error(`脚本名仅支持字母数字_-: ${base}`);
    const tasks = readTasks();
    if (tasks.some((t) => t.name === base) || fs.existsSync(plistFile(base))) {
      throw new Error(`同名任务已存在: ${base}`);
    }
    const task = {
      name: base,
      label: base,
      preset: false,
      enabled: true,
      keepAlive: !!keepAlive,
      scriptPath,
      command: ['/bin/bash', scriptPath],
      workingDirectory: path.dirname(scriptPath),
      logOut: path.join(logsDir, `${base}.log`),
      logErr: path.join(logsDir, `${base}.log`),
    };
    tasks.push(task);
    writeTasks(tasks);
    await enable(task);
    return task;
  }

  async function remove(name) {
    const task = find(name);
    if (task.preset) throw new Error(`内置任务不可删除: ${name}`);
    await disable(task);
    fs.rmSync(plistFile(name), { force: true });
    writeTasks(readTasks().filter((t) => t.name !== name));
  }

  async function toggle(name, enabled) {
    const task = find(name);
    task.enabled = !!enabled;
    writeTasks(readTasks().map((t) => (t.name === name ? task : t)));
    if (enabled) {
      await enable(task);
    } else {
      await disable(task);
    }
  }

  async function runNow(name) {
    const task = find(name);
    if (!fs.existsSync(plistFile(task.name))) {
      if (!task.enabled) throw new Error(`任务已禁用，请先启用: ${name}`);
      await enable(task);
    }
    await launchd.kickstart(plist.labelFor(name));
  }

  async function getLog(name, lines = 50) {
    const task = find(name);
    const file = logFile(task);
    if (!fs.existsSync(file)) return '（暂无日志）';
    const text = fs.readFileSync(file, 'utf8');
    const arr = text.split('\n');
    return arr.slice(Math.max(0, arr.length - 1 - lines)).join('\n');
  }

  // 打开 app 时对账：缺失 plist 重建；enabled 未加载的补注册
  async function syncOnStartup() {
    ensureDirs();
    for (const task of readTasks()) {
      const loaded = (await launchd.status(plist.labelFor(task.name))).loaded;
      if (!fs.existsSync(plistFile(task.name))) writePlist(task);
      if (task.enabled && !loaded) {
        await launchd.bootstrap(plistFile(task.name));
      }
    }
  }

  return { list, add, remove, toggle, runNow, getLog, syncOnStartup };
}

module.exports = { makeTasks };
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm test`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && git add lib/tasks.js test/tasks.test.js && git commit -m "feat: 任务业务层"
```

---

### Task 6: Electron IPC + 完整界面

**Files:**
- Modify: `autostart-manager/main.js`（追加 IPC）
- Modify: `autostart-manager/preload.js`（暴露 api）
- Modify: `autostart-manager/renderer/index.html`（完整界面）

**Interfaces:**
- Consumes: Task 5 的 tasks api 全部方法
- Produces: `window.api.{list,chooseScript,add,remove,toggle,run,getLog}`（渲染层唯一入口）

- [ ] **Step 1: main.js 增加 IPC 与启动对账**

```js
const { app, BrowserWindow, ipcMain, dialog } = require('electron');
const path = require('node:path');
const { makeTasks } = require('./lib/tasks');

let tasks;

function createWindow() {
  const win = new BrowserWindow({
    width: 780,
    height: 600,
    title: '开机自启动管家',
    webPreferences: { preload: path.join(__dirname, 'preload.js') },
  });
  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
}

app.whenReady().then(async () => {
  tasks = makeTasks();
  await tasks.syncOnStartup();

  ipcMain.handle('tasks:list', () => tasks.list());
  ipcMain.handle('dialog:chooseScript', async (e) => {
    const r = await dialog.showOpenDialog({
      title: '选择要开机运行的 sh 脚本',
      filters: [{ name: 'Shell 脚本', extensions: ['sh', 'command'] }, { name: '所有文件', extensions: ['*'] }],
      properties: ['openFile'],
    });
    return r.canceled ? null : r.filePaths[0];
  });
  ipcMain.handle('tasks:add', (e, payload) => tasks.add(payload));
  ipcMain.handle('tasks:remove', (e, name) => tasks.remove(name));
  ipcMain.handle('tasks:toggle', (e, name, enabled) => tasks.toggle(name, enabled));
  ipcMain.handle('tasks:run', (e, name) => tasks.runNow(name));
  ipcMain.handle('tasks:log', (e, name) => tasks.getLog(name));

  createWindow();
});
app.on('window-all-closed', () => app.quit());
```

- [ ] **Step 2: preload.js 暴露 api**

```js
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('api', {
  list: () => ipcRenderer.invoke('tasks:list'),
  chooseScript: () => ipcRenderer.invoke('dialog:chooseScript'),
  add: (payload) => ipcRenderer.invoke('tasks:add', payload),
  remove: (name) => ipcRenderer.invoke('tasks:remove', name),
  toggle: (name, enabled) => ipcRenderer.invoke('tasks:toggle', name, enabled),
  run: (name) => ipcRenderer.invoke('tasks:run', name),
  getLog: (name) => ipcRenderer.invoke('tasks:log', name),
});
```

- [ ] **Step 3: renderer/index.html 完整界面**

单卡片列表；顶栏「＋ 添加脚本」；卡片含名称/脚本路径/状态徽章/开关/立即运行/日志/删除；日志以底部抽屉展示。全部内联，零外部依赖。

```html
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>开机自启动管家</title>
<style>
  * { box-sizing: border-box; margin: 0; }
  body { font: 14px/1.6 -apple-system, "PingFang SC", sans-serif; background: #f5f6f8; color: #1d2129; padding: 20px; }
  header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
  h1 { font-size: 18px; }
  button { cursor: pointer; border: none; border-radius: 6px; padding: 7px 14px; font-size: 13px; }
  .btn-add { background: #165dff; color: #fff; }
  .btn-add:hover { background: #4080ff; }
  .card { background: #fff; border-radius: 10px; padding: 14px 16px; margin-bottom: 12px; box-shadow: 0 1px 3px rgba(0,0,0,.06); }
  .row { display: flex; align-items: center; gap: 10px; }
  .name { font-weight: 600; font-size: 15px; }
  .badge { font-size: 12px; padding: 1px 8px; border-radius: 10px; }
  .badge.running { background: #e8ffea; color: #00b42a; }
  .badge.stopped { background: #f2f3f5; color: #86909c; }
  .badge.failed { background: #ffece8; color: #f53f3f; }
  .preset { background: #fff7e8; color: #d25f00; font-size: 12px; padding: 1px 8px; border-radius: 10px; }
  .script-path { color: #86909c; font-size: 12px; margin-top: 4px; word-break: break-all; }
  .actions { margin-left: auto; display: flex; gap: 8px; align-items: center; }
  .btn-ghost { background: #f2f3f5; color: #4e5969; }
  .btn-ghost:hover { background: #e5e6eb; }
  .btn-danger { background: #ffece8; color: #f53f3f; }
  .switch { position: relative; width: 40px; height: 22px; }
  .switch input { opacity: 0; width: 0; height: 0; }
  .slider { position: absolute; inset: 0; background: #c9cdd4; border-radius: 22px; transition: .2s; }
  .slider::before { content: ""; position: absolute; width: 18px; height: 18px; border-radius: 50%; background: #fff; top: 2px; left: 2px; transition: .2s; }
  .switch input:checked + .slider { background: #00b42a; }
  .switch input:checked + .slider::before { transform: translateX(18px); }
  #log-drawer { display: none; background: #1d2129; color: #a9d6a9; font: 12px/1.5 Menlo, monospace; border-radius: 10px; padding: 14px; margin-top: 12px; white-space: pre-wrap; max-height: 260px; overflow: auto; }
  #toast { position: fixed; left: 50%; bottom: 30px; transform: translateX(-50%); background: #1d2129; color: #fff; padding: 8px 18px; border-radius: 8px; display: none; }
  .empty { text-align: center; color: #86909c; padding: 60px 0; }
</style>
</head>
<body>
<header>
  <h1>开机自启动管家</h1>
  <button class="btn-add" onclick="chooseAndAdd()">＋ 添加脚本</button>
</header>
<div id="list"></div>
<div id="log-drawer"></div>
<div id="toast"></div>
<script>
const $ = (s) => document.querySelector(s);
let logName = null;

function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.style.display = 'block';
  setTimeout(() => (t.style.display = 'none'), 2500);
}

function badge(t) {
  if (t.pid) return '<span class="badge running">运行中</span>';
  if (!t.enabled) return '<span class="badge stopped">已禁用</span>';
  if (t.loaded && t.lastExit && t.lastExit !== '0') return `<span class="badge failed">上次退出码 ${t.lastExit}</span>`;
  if (t.loaded) return '<span class="badge stopped">已注册</span>';
  return '<span class="badge stopped">未加载</span>';
}

async function render() {
  const tasks = await window.api.list();
  $('#list').innerHTML = tasks.length === 0
    ? '<div class="empty">暂无任务，点右上角「＋ 添加脚本」开始</div>'
    : tasks.map((t) => `
      <div class="card">
        <div class="row">
          <span class="name">${t.label || t.name}</span>
          ${t.preset ? '<span class="preset">内置</span>' : ''}
          ${badge(t)}
          <div class="actions">
            <label class="switch" title="启用/禁用">
              <input type="checkbox" ${t.enabled ? 'checked' : ''} onchange="toggle('${t.name}', this.checked)">
              <span class="slider"></span>
            </label>
            <button class="btn-ghost" onclick="runNow('${t.name}')">立即运行</button>
            <button class="btn-ghost" onclick="showLog('${t.name}')">日志</button>
            ${t.preset ? '' : `<button class="btn-danger" onclick="remove('${t.name}')">删除</button>`}
          </div>
        </div>
        <div class="script-path">${t.scriptPath || t.command.join(' ')}</div>
      </div>`).join('');
  if (logName) await showLog(logName, true);
}

async function chooseAndAdd() {
  const scriptPath = await window.api.chooseScript();
  if (!scriptPath) return;
  try {
    await window.api.add({ scriptPath, keepAlive: false });
    toast('已添加并启用，下次登录自动运行');
    await render();
  } catch (e) {
    toast('添加失败：' + e.message);
  }
}

async function toggle(name, enabled) {
  try {
    await window.api.toggle(name, enabled);
    toast(enabled ? '已启用' : '已禁用');
    await render();
  } catch (e) { toast(e.message); await render(); }
}

async function runNow(name) {
  try {
    await window.api.run(name);
    toast('已触发运行');
    setTimeout(render, 800);
  } catch (e) { toast('运行失败：' + e.message); }
}

async function remove(name) {
  if (!confirm(`确定删除任务「${name}」？将同时取消其开机自启。`)) return;
  try {
    await window.api.remove(name);
    toast('已删除');
    await render();
  } catch (e) { toast(e.message); }
}

async function showLog(name, keep) {
  if (!keep) {
    logName = logName === name ? null : name;
    if (!logName) { $('#log-drawer').style.display = 'none'; return; }
  }
  const text = await window.api.getLog(logName);
  const drawer = $('#log-drawer');
  drawer.textContent = text;
  drawer.style.display = 'block';
  drawer.scrollTop = drawer.scrollHeight;
}

render();
</script>
</body>
</html>
```

- [ ] **Step 4: 手动验证**

Run: `npm start`
Expected（逐项核对）:
1. 列表出现「Consul 服务注册中心」「证书同步 /tmp/certs」两张内置卡片，均带「内置」徽章，无删除按钮
2. 状态徽章反映真实 launchd 状态（`launchctl print gui/$(id -u)/com.vfund.autostart.consul` 交叉比对）
3. 「＋ 添加脚本」→ 系统文件选择框（过滤 .sh）→ 选一个测试脚本 → 卡片出现且提示成功
4. 新卡片「立即运行」→ 对应日志文件有输出；「日志」抽屉展示内容
5. 关闭内置任务开关 → `launchctl print gui/$(id -u)/com.vfund.autostart.certs-sync` 报 Could not find service；再开 → 恢复
6. 删除测试任务卡片 → plist 文件消失

- [ ] **Step 5: Commit**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && git add main.js preload.js renderer/ && git commit -m "feat: 界面与 IPC"
```

---

### Task 7: 打包 + 实机验收

**Files:**
- Create: `autostart-manager/docs/USAGE.md`

**Interfaces:**
- Consumes: 前 6 个任务全部产物

- [ ] **Step 1: 打包**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && npm run dist
```

Expected: `dist/开机自启动管家-1.0.0-arm64.dmg` 与 `dist/mac-arm64/开机自启动管家.app` 生成；未签名告警可忽略（identity: null）

- [ ] **Step 2: plutil 实机校验全部已生成 plist**

```bash
plutil -lint ~/Library/LaunchAgents/com.vfund.autostart.*.plist
```

Expected: 每个 OK

- [ ] **Step 3: kickstart 实跑 certs-sync 并验证**

```bash
launchctl kickstart gui/$(id -u)/com.vfund.autostart.certs-sync && diff -r /tmp/certs ~/Documents/certs 2>&1 | grep -v '.DS_Store' ; consul members
```

Expected: diff 仅 .DS_Store 差异；`consul members` 列出 my-mac-consul（kickstart consul 后）

- [ ] **Step 4: 使用说明** `docs/USAGE.md`

```markdown
# 使用说明

打开 app 即看到全部开机任务。日常只用两个动作：

## 添加开机脚本
1. 点右上角「＋ 添加脚本」
2. 选中你的 .sh 文件 → 自动启用，下次登录自动运行

## 任务卡片
- 开关：启用/禁用该任务的开机自启
- 立即运行：马上执行一次
- 日志：查看最近输出
- 删除：移除任务（内置任务不可删，只能禁用）

## 内置任务
- Consul：登录后自动启动本机 consul（数据目录 ~/consul）
- 证书同步 /tmp/certs：登录后将 ~/Documents/certs 同步到 /tmp/certs（rsync 拷贝覆盖）

## 注意
- 开机执行由 macOS launchd 完成，本工具不需要一直开着
- 脚本内可直接使用 brew 等命令（已注入完整 PATH）
- 打包：npm run dist 产出 dist/*.dmg；本地调试：npm start
```

- [ ] **Step 5: 最终验收（用户执行）**

1. 双击 `dist/mac-arm64/开机自启动管家.app` 首次运行（右键 → 打开绕过 Gatekeeper）
2. 重启电脑，登录后验证：`consul members` 有输出、`ls /tmp/certs` 有证书
3. 验收通过后按需把 .app 拖入「应用程序」

- [ ] **Step 6: Commit**

```bash
cd /Users/zhangling/IdeaProjects/vfund/docker/autostart-manager && git add docs/USAGE.md && git commit -m "docs: 使用说明"
```
