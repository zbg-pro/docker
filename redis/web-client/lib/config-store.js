const fs = require('node:fs/promises');
const path = require('node:path');
const crypto = require('node:crypto');

class ValidationError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ValidationError';
    this.status = 400;
  }
}

const DEFAULTS = {
  password: '',
  tls: false,
  caCertPath: '',
  skipHostnameVerify: false,
  cluster: true,
  db: 0,
};

function validateConnection(data) {
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new ValidationError('连接配置无效');
  }
  if (typeof data.name !== 'string' || !data.name.trim()) {
    throw new ValidationError('连接名称不能为空');
  }
  if (typeof data.host !== 'string' || !data.host.trim()) {
    throw new ValidationError('主机地址不能为空');
  }
  const port = Number(data.port);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new ValidationError('端口必须是 1-65535 的整数');
  }
  const cluster = Boolean(data.cluster);
  const db = Number(data.db);
  if (!Number.isInteger(db) || db < 0) {
    throw new ValidationError('db 必须是非负整数');
  }
  if (cluster && db !== 0) {
    throw new ValidationError('集群模式下 db 必须为 0');
  }
}

function sanitize(conn) {
  if (!conn) return conn;
  const { password, ...rest } = conn;
  return { ...rest, hasPassword: Boolean(password) };
}

function createConfigStore(filePath) {
  let cache = null;
  let loading = null;

  async function load() {
    if (cache) return cache;
    if (loading) return loading;
    loading = (async () => {
      try {
        const text = await fs.readFile(filePath, 'utf8');
        const parsed = JSON.parse(text);
        cache = Array.isArray(parsed) ? parsed : [];
      } catch (err) {
        if (err.code === 'ENOENT') {
          cache = [];
        } else {
          throw err;
        }
      } finally {
        loading = null;
      }
      return cache;
    })();
    return loading;
  }

  async function save(next) {
    cache = next;
    await fs.mkdir(path.dirname(filePath), { recursive: true });
    const tmp = `${filePath}.tmp`;
    await fs.writeFile(tmp, JSON.stringify(next, null, 2), 'utf8');
    await fs.rename(tmp, filePath);
  }

  return {
    async list() {
      return [...(await load())];
    },

    async get(id) {
      return (await load()).find((c) => c.id === id);
    },

    async create(data) {
      const conn = { ...DEFAULTS, ...data };
      validateConnection(conn);
      const list = await load();
      const created = { ...conn, id: crypto.randomUUID() };
      await save([...list, created]);
      return created;
    },

    async update(id, data) {
      const list = await load();
      const idx = list.findIndex((c) => c.id === id);
      if (idx === -1) {
        const err = new Error('连接不存在');
        err.status = 404;
        throw err;
      }
      const next = { ...list[idx], ...data, id };
      validateConnection(next);
      const out = [...list];
      out[idx] = next;
      await save(out);
      return next;
    },

    async remove(id) {
      const list = await load();
      const next = list.filter((c) => c.id !== id);
      await save(next);
      return next.length !== list.length;
    },
  };
}

module.exports = { createConfigStore, sanitize, validateConnection, ValidationError, DEFAULTS };
