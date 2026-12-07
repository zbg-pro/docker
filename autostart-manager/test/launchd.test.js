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
