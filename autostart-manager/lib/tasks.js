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
  const logFile = (task) => task.viewLog || task.logOut || paths.logPath(task.name);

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
    const task = readTasks().find((t) => t.name === name);
    if (!task) return '（任务已删除）';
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
