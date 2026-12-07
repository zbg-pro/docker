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
      scriptPath: path.join(consulDir, 'start.sh'),
      command: ['/bin/bash', path.join(consulDir, 'start.sh')],
      workingDirectory: consulDir,
      logOut: paths.logPath('consul'),
      logErr: paths.logPath('consul'),
      viewLog: path.join(consulDir, 'consul.log'),
    },
    {
      name: 'certs-sync',
      label: '证书同步 /tmp/certs',
      preset: true,
      enabled: true,
      keepAlive: false,
      scriptPath: null,
      // 源目录放 home 根下（~/backup/certs），避开 ~/Documents 的 TCC 保护：
      // 登录瞬间 launchd 直接跑 rsync 访问 Documents 会被 macOS 隐私机制拒绝（Operation not permitted）
      command: ['/usr/bin/rsync', '-av', '--delete',
        path.join(home, 'backup', 'certs') + '/', '/tmp/certs/'],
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
