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
