const express = require('express');
const { sanitize } = require('../lib/config-store');

function notFound() {
  return Object.assign(new Error('连接不存在'), { status: 404 });
}

function connectionsRouter({ store, getOrCreate, closeClient, getTopology }) {
  const router = express.Router();

  router.get('/', async (req, res, next) => {
    try {
      const list = await store.list();
      // 本地工具（仅 127.0.0.1）：允许前端把含密码的完整配置同步到浏览器 localStorage
      if (req.query.withPassword === '1') {
        res.json(list);
        return;
      }
      res.json(list.map(sanitize));
    } catch (err) {
      next(err);
    }
  });

  router.post('/', async (req, res, next) => {
    try {
      const created = await store.create(req.body || {});
      res.status(201).json(sanitize(created));
    } catch (err) {
      next(err);
    }
  });

  router.put('/:id', async (req, res, next) => {
    try {
      const data = { ...(req.body || {}) };
      if (data.password === '__KEEP__') delete data.password;
      const updated = await store.update(req.params.id, data);
      closeClient(updated.id);
      res.json(sanitize(updated));
    } catch (err) {
      next(err);
    }
  });

  router.delete('/:id', async (req, res, next) => {
    try {
      const conn = await store.get(req.params.id);
      if (!conn) throw notFound();
      closeClient(conn.id);
      await store.remove(conn.id);
      res.json({ ok: true });
    } catch (err) {
      next(err);
    }
  });

  router.post('/:id/test', async (req, res) => {
    try {
      const conn = await store.get(req.params.id);
      if (!conn) throw notFound();
      closeClient(conn.id);
      const client = await getOrCreate(conn);
      await client.ping();
      const topology = conn.cluster ? await getTopology(client) : [];
      res.json({ ok: true, topology });
    } catch (err) {
      res.json({ ok: false, message: err.message || '连接失败' });
    }
  });

  return router;
}

module.exports = connectionsRouter;
