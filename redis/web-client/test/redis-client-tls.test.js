const { test } = require('node:test');
const assert = require('node:assert/strict');
const { execSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const tls = require('node:tls');

const { probeTls } = require('../lib/redis-client');

function hasOpenssl() {
  try {
    execSync('openssl version', { stdio: 'ignore' });
    return true;
  } catch {
    return false;
  }
}

const skip = !hasOpenssl() ? '本机没有 openssl，跳过 TLS 端到端测试' : false;

test('Focus 1 端到端：正确 CA 握手成功，错误 CA 必须失败', { skip }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rweb-tls-'));
  const gen = (cmd) => execSync(cmd, { cwd: dir, stdio: 'ignore' });

  gen('openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 1 -subj "/CN=test-ca"');
  gen('openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr -subj "/CN=localhost"');
  gen('openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out server.pem -days 1');
  gen('openssl req -x509 -newkey rsa:2048 -nodes -keyout wrong.key -out wrong.pem -days 1 -subj "/CN=wrong-ca"');

  const server = tls.createServer({
    key: fs.readFileSync(path.join(dir, 'server.key')),
    cert: fs.readFileSync(path.join(dir, 'server.pem')),
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;

  const conn = {
    host: '127.0.0.1',
    port,
    tls: true,
    caCertPath: path.join(dir, 'ca.pem'),
    skipHostnameVerify: true,
  };

  try {
    const goodErr = await probeTls(conn, fs.readFileSync(path.join(dir, 'ca.pem'), 'utf8'));
    assert.equal(goodErr, null, `正确 CA 应握手成功，实际：${goodErr}`);

    const badErr = await probeTls(conn, fs.readFileSync(path.join(dir, 'wrong.pem'), 'utf8'));
    assert.ok(badErr, '错误 CA 必须握手失败');
    assert.match(badErr, /unable to verify|self.signed|CERT_|certificate/i);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});
