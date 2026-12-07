const express = require('express');
const { readKey, applyEdit } = require('../lib/values');
const { getNodeClient } = require('../lib/redis-client');

function badRequest(message) {
  return Object.assign(new Error(message), { status: 400 });
}

function notFound(message) {
  return Object.assign(new Error(message), { status: 404 });
}

function clampCount(raw, fallback = 50) {
  const n = Number(raw);
  if (!Number.isFinite(n) || n < 1) return fallback;
  return Math.min(Math.floor(n), 500);
}

// 单轮 SCAN COUNT：缺省/非法用 5000，越界 clamp 到 100–50000
function clampScanCount(raw, fallback = 5000) {
  if (raw === undefined || raw === null || String(raw).trim() === '') return fallback;
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(Math.max(Math.floor(n), 100), 50000);
}

function parseRounds(raw, fallback = 100) {
  if (raw === undefined || raw === null || String(raw).trim() === '') return fallback;
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(Math.max(Math.floor(n), 1), 500);
}

function keysRouter({ store, scanner, audit, getOrCreate, getTopology }) {
  const router = express.Router();

  async function requireConn(req) {
    const connId = req.query.connId || (req.body && req.body.connId);
    if (!connId) throw badRequest('缺少 connId 参数');
    const conn = await store.get(connId);
    if (!conn) throw notFound('连接不存在');
    const client = await getOrCreate(conn);
    return { conn, client };
  }

  async function masterNodes(conn, client) {
    if (!conn.cluster) return [{ host: conn.host, port: Number(conn.port) }];
    const topology = await getTopology(client);
    return topology.map((range) => range.master);
  }

  // 集群下 key 分布在不同槽，pipeline 会因跨槽报错；改按 key 并发（每批 50）
  async function enrichKeys(client, keys) {
    if (!keys.length) return [];
    const enriched = [];
    for (let offset = 0; offset < keys.length; offset += 50) {
      const chunk = keys.slice(offset, offset + 50);
      const rows = await Promise.all(
        chunk.map(async (key) => {
          try {
            const [type, ttl] = await Promise.all([client.type(key), client.ttl(key)]);
            return { key, type: String(type), ttl };
          } catch {
            return { key, type: '?', ttl: null };
          }
        })
      );
      enriched.push(...rows);
    }
    return enriched;
  }

  router.get('/keys', async (req, res, next) => {
    try {
      const { conn, client } = await requireConn(req);
      const pattern = String(req.query.pattern || '');
      const count = clampCount(req.query.count);
      const rounds = parseRounds(req.query.rounds);
      const scanCount = clampScanCount(req.query.scanCount);
      const nodes = await masterNodes(conn, client);

      let sessionId = req.query.sessionId ? String(req.query.sessionId) : null;
      if (!sessionId) {
        sessionId = scanner.start({ nodes, pattern, count, connId: conn.id }).sessionId;
      }

      const clients = await Promise.all(
        nodes.map(async (node) => {
          if (!conn.cluster) return { node, client };
          try {
            return { node, client: await getNodeClient(conn, node) };
          } catch (err) {
            return { node, client: null, error: `节点 ${node.host}:${node.port} 连接失败：${err.message}` };
          }
        })
      );

      const page = await scanner.page(sessionId, {
        clients,
        count,
        connId: conn.id,
        maxRounds: rounds,
        scanCount,
      });
      const keys = await enrichKeys(client, page.keys);
      res.json({
        sessionId,
        keys,
        done: page.done,
        errors: page.errors,
        dedupeLimited: page.dedupeLimited,
        scannedRounds: page.scannedRounds,
        scanCount,
        rounds,
      });
    } catch (err) {
      next(err);
    }
  });

  router.get('/key', async (req, res, next) => {
    try {
      const { conn, client } = await requireConn(req);
      const key = String(req.query.key || '');
      if (!key) throw badRequest('缺少 key 参数');

      const topology = conn.cluster ? await getTopology(client) : [];
      const data = await readKey(client, key, {
        topology,
        cursor: req.query.cursor,
        count: clampCount(req.query.count),
        start: req.query.start !== undefined ? Number(req.query.start) : undefined,
        end: req.query.end !== undefined ? Number(req.query.end) : undefined,
      });
      res.json(data);
    } catch (err) {
      next(err);
    }
  });

  router.post('/key/edit', async (req, res, next) => {
    try {
      const body = req.body || {};
      const { conn, client } = await requireConn(req);
      const key = String(body.key || '');
      if (!key) throw badRequest('缺少 key 参数');

      const result = await applyEdit(client, key, body.edit, { conn, audit });
      res.json(result);
    } catch (err) {
      next(err);
    }
  });

  router.get('/topology', async (req, res, next) => {
    try {
      const { conn, client } = await requireConn(req);
      const topology = conn.cluster ? await getTopology(client) : [];
      // 单机模式连到集群节点时给出明确提示（否则用户会以为"集群模式不通"）
      let clusterHint = null;
      if (!conn.cluster) {
        try {
          const info = String(await client.call('cluster', 'info'));
          if (/cluster_enabled:1/.test(info)) {
            clusterHint =
              '该节点属于集群：建议在连接配置中勾选「集群模式」（等价 redis-cli -c），否则只能看到当前节点的数据';
          }
        } catch {
          /* 非集群节点返回错误，忽略 */
        }
      }
      res.json({ masters: topology.map((range) => range.master), slots: topology, clusterHint });
    } catch (err) {
      next(err);
    }
  });

  return router;
}

module.exports = keysRouter;
