const path = require('node:path');
const express = require('express');

const { createConfigStore } = require('./lib/config-store');
const { createScanner } = require('./lib/scanner');
const { createAudit } = require('./lib/audit');
const redisClient = require('./lib/redis-client');
const connectionsRouter = require('./routes/connections');
const keysRouter = require('./routes/keys');

function createApp(overrides = {}) {
  const store =
    overrides.store ||
    createConfigStore(process.env.CONNECTIONS_PATH || path.join(__dirname, 'data', 'connections.json'));
  const scanner = overrides.scanner || createScanner();
  const audit =
    overrides.audit || createAudit(process.env.AUDIT_PATH || path.join(__dirname, 'data', 'audit.log'));
  const getClient = overrides.getClient || redisClient.getOrCreate;
  const close = overrides.closeClient || redisClient.closeClient;
  const topology = overrides.getTopology || redisClient.getTopology;

  const app = express();
  app.use(express.json({ limit: '2mb' }));

  app.use(
    '/api/connections',
    connectionsRouter({ store, getOrCreate: getClient, closeClient: close, getTopology: topology })
  );
  app.use('/api', keysRouter({ store, scanner, audit, getOrCreate: getClient, getTopology: topology }));

  app.use(express.static(path.join(__dirname, 'public')));

  app.use((req, res) => {
    res.status(404).json({ message: '接口不存在' });
  });

  // eslint-disable-next-line no-unused-vars
  app.use((err, req, res, next) => {
    const status = err.status || 500;
    if (status >= 500) console.error('[error]', err);
    res.status(status).json({ message: err.message || '服务器内部错误' });
  });

  return app;
}

if (require.main === module) {
  const app = createApp();
  const startPort = Number(process.env.PORT) || 7380;
  let attempt = 0;

  function listen(port) {
    const server = app.listen(port, '127.0.0.1', () => {
      console.log(`Redis Web Client 已启动: http://127.0.0.1:${port}`);
    });
    server.on('error', (err) => {
      if (err.code === 'EADDRINUSE' && attempt < 10) {
        attempt += 1;
        listen(port + 1);
      } else {
        console.error('启动失败:', err.message);
        process.exit(1);
      }
    });
  }

  listen(startPort);
}

module.exports = { createApp };
