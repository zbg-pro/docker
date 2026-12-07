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

test('keepAlive 非 true（如字符串 yes）输出 false', () => {
  const xml = plist.buildPlist({
    name: 'demo', command: ['x'], workingDirectory: '/tmp',
    logOut: '/tmp/a.log', logErr: '/tmp/a.log', keepAlive: 'yes',
  });
  assert.ok(xml.includes('<key>KeepAlive</key>\n  <false/>'));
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
