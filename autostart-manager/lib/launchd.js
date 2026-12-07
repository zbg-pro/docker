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
      // 真实 launchctl print 对未加载服务非零退出；空输出同样视为未加载
      if (!stdout.trim()) return { loaded: false, pid: null, lastExit: null };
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
