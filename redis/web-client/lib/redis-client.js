const fs = require('node:fs/promises');
const tls = require('node:tls');
const Redis = require('ioredis');

// ---------- slot 计算（CRC16-XMODEM，与 Redis Cluster 一致） ----------

function crc16(buf) {
  let crc = 0;
  for (const byte of buf) {
    crc ^= byte << 8;
    for (let i = 0; i < 8; i += 1) {
      crc = crc & 0x8000 ? ((crc << 1) ^ 0x1021) : crc << 1;
      crc &= 0xffff;
    }
  }
  return crc;
}

function hashTag(key) {
  const start = key.indexOf('{');
  if (start === -1) return key;
  const end = key.indexOf('}', start + 1);
  if (end === -1 || end === start + 1) return key;
  return key.slice(start + 1, end);
}

function keySlot(key) {
  return crc16(Buffer.from(hashTag(String(key)), 'utf8')) % 16384;
}

// ---------- 连接选项 ----------

function buildTlsOptions(conn, caContent) {
  if (!conn.tls) return undefined;
  const tls = { ca: caContent };
  // 与 redis-cli --no-verify-hostname 等价：只跳过 hostname 校验，
  // rejectUnauthorized 保持默认 true，CA 链验证仍然生效。
  if (conn.skipHostnameVerify) tls.checkServerIdentity = () => undefined;
  return tls;
}

function buildRedisOptions(conn, caContent) {
  const options = {
    host: conn.host,
    port: Number(conn.port),
    connectTimeout: 5000,
    maxRetriesPerRequest: 1,
    lazyConnect: true,
    retryStrategy: (times) => (times > 2 ? null : Math.min(times * 200, 400)),
  };
  if (conn.password) options.password = conn.password;
  const tls = buildTlsOptions(conn, caContent);
  if (tls) options.tls = tls;
  if (!conn.cluster) options.db = Number(conn.db || 0);
  return options;
}

async function readCaContent(conn) {
  if (!conn.tls) return undefined;
  if (!conn.caCertPath) {
    throw Object.assign(new Error('TLS 已开启但未配置 CA 证书路径'), { status: 400 });
  }
  try {
    return await fs.readFile(conn.caCertPath, 'utf8');
  } catch {
    throw Object.assign(new Error(`CA 证书不可读: ${conn.caCertPath}`), { status: 400 });
  }
}

function waitReady(client, timeoutMs = 10000) {
  if (client.status === 'ready') return Promise.resolve();
  return new Promise((resolve, reject) => {
    let settled = false;
    let errorSeen = null;
    let errorTimer = null;
    const onReady = () => finish();
    const onError = (err) => {
      if (settled) return;
      errorSeen = err;
      if (!errorTimer) errorTimer = setTimeout(() => finish(new Error(`连接失败: ${errorSeen.message}`)), 800);
    };
    const timer = setTimeout(() => finish(new Error('连接超时（10s），请检查地址/密码/证书是否正确')), timeoutMs);

    function finish(err) {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      clearTimeout(errorTimer);
      client.removeListener('ready', onReady);
      client.removeListener('error', onError);
      if (err) reject(Object.assign(err, { status: 502 }));
      else resolve();
    }

    client.on('ready', onReady);
    client.on('error', onError);
  });
}


// ---------- 连接失败诊断 ----------

function explainTlsError(tlsError) {
  const raw = String(tlsError || '');
  if (/altnames|does not match/i.test(raw)) {
    return (
      `TLS 证书校验失败：${raw}\n` +
      '该证书可能是 CN-only 无 SAN（没有可用的 hostname），请在连接配置中勾选「跳过 hostname 校验」' +
      '（等价 redis-cli --no-verify-hostname），CA 链验证仍然保留。'
    );
  }
  if (/unable to verify|self.signed|CERT_|certificate/i.test(raw)) {
    return (
      `TLS 证书链验证失败：${raw}\n` +
      '请检查 CA 证书路径是否与集群同一张 CA，以及是否在公司网络/VPN 内。'
    );
  }
  return `TLS 连接失败：${raw}\n请检查网络（VPN）、CA 证书路径是否正确。`;
}

function explainClusterFailure(baseMessage) {
  return (
    `${baseMessage}\n` +
    '入口 TLS 可达，请依次检查：① 密码是否正确；② 是否勾选「集群模式」（等价 redis-cli -c）；' +
    '③ 集群内部节点是 IP 时，证书通常不含 IP SAN，必须在连接配置中勾选「跳过 hostname 校验」' +
    '（等价 redis-cli --no-verify-hostname），否则节点握手会失败。'
  );
}

function probeTls(conn, caContent, timeoutMs = 5000) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (error) => {
      if (!settled) {
        settled = true;
        resolve(error);
      }
    };
    const socket = tls.connect(
      {
        host: conn.host,
        port: Number(conn.port),
        ca: caContent,
        servername: conn.host,
        ...(conn.skipHostnameVerify ? { checkServerIdentity: () => undefined } : {}),
        timeout: timeoutMs,
      },
      () => {
        socket.end();
        finish(null);
      }
    );
    socket.on('error', (err) => finish(err.message));
    socket.on('timeout', () => {
      socket.destroy();
      finish('TLS 探测超时（5s）');
    });
  });
}

async function diagnoseFailure(conn, caContent, err) {
  if (!conn.tls) return err.message;
  const tlsError = await probeTls(conn, caContent);
  if (tlsError) return explainTlsError(tlsError);
  return explainClusterFailure(err.message);
}

async function createClient(conn) {
  const caContent = await readCaContent(conn);
  const base = buildRedisOptions(conn, caContent);

  let client;
  if (conn.cluster) {
    const { host, port, lazyConnect, ...redisOptions } = base;
    client = new Redis.Cluster([{ host, port }], {
      redisOptions,
      clusterRetryStrategy: (times) => (times > 2 ? null : 500),
      enableOfflineQueue: false,
    });
    try {
      await waitReady(client);
    } catch (err) {
      try {
        client.disconnect();
      } catch {
        /* 已断开 */
      }
      throw Object.assign(new Error(await diagnoseFailure(conn, caContent, err)), { status: 502 });
    }
  } else {
    client = new Redis(base);
    try {
      await client.connect();
    } catch (err) {
      try {
        client.disconnect();
      } catch {
        /* 已断开 */
      }
      const message = conn.tls ? await diagnoseFailure(conn, caContent, err) : err.message;
      throw Object.assign(new Error(message), { status: 502 });
    }
  }
  return client;
}

// ---------- 客户端注册表 ----------

const registry = new Map();
const nodeRegistry = new Map();

async function getOrCreate(conn) {
  const existing = registry.get(conn.id);
  if (existing && existing.status === 'ready') return existing;
  if (existing) {
    try {
      existing.disconnect();
    } catch {
      /* 已断开 */
    }
    registry.delete(conn.id);
  }
  const client = await createClient(conn);
  registry.set(conn.id, client);
  return client;
}

function closeNodeClients(connId) {
  for (const [key, client] of nodeRegistry) {
    if (!key.startsWith(`${connId}|`)) continue;
    try {
      client.disconnect();
    } catch {
      /* 已断开 */
    }
    nodeRegistry.delete(key);
  }
}

function closeClient(connId) {
  const client = registry.get(connId);
  if (client) {
    try {
      client.disconnect();
    } catch {
      /* 已断开 */
    }
    registry.delete(connId);
  }
  closeNodeClients(connId);
}

function closeAll() {
  for (const id of [...registry.keys()]) closeClient(id);
  for (const key of [...nodeRegistry.keys()]) {
    const client = nodeRegistry.get(key);
    try {
      client.disconnect();
    } catch {
      /* 已断开 */
    }
    nodeRegistry.delete(key);
  }
}

// 集群模式下对单个 master 的直连客户端（SCAN 逐节点、避免只扫一个节点）
async function getNodeClient(conn, node) {
  const key = `${conn.id}|${node.host}:${node.port}`;
  const existing = nodeRegistry.get(key);
  if (existing && existing.status === 'ready') return existing;
  if (existing) {
    try {
      existing.disconnect();
    } catch {
      /* 已断开 */
    }
    nodeRegistry.delete(key);
  }
  const single = { ...conn, cluster: false, host: node.host, port: Number(node.port), db: 0 };
  const client = await createClient(single);
  nodeRegistry.set(key, client);
  return client;
}

// ---------- 拓扑 ----------

function toText(value) {
  return Buffer.isBuffer(value) ? value.toString('utf8') : String(value);
}

function parseClusterSlots(reply) {
  if (!Array.isArray(reply)) return [];
  return reply
    .filter((row) => Array.isArray(row) && row.length >= 3)
    .map((row) => {
      const [start, end, master, ...replicas] = row;
      return {
        start: Number(start),
        end: Number(end),
        master: {
          host: toText(master[0]),
          port: Number(master[1]),
          id: master[2] ? toText(master[2]) : undefined,
        },
        replicas: replicas
          .filter((r) => Array.isArray(r) && r.length >= 2)
          .map((r) => ({
            host: toText(r[0]),
            port: Number(r[1]),
            id: r[2] ? toText(r[2]) : undefined,
          })),
      };
    })
    .sort((a, b) => a.start - b.start);
}

function findSlotOwner(topology, slot) {
  for (const range of topology || []) {
    if (slot >= range.start && slot <= range.end) {
      return { host: range.master.host, port: range.master.port };
    }
  }
  return null;
}

async function getTopology(client) {
  if (!client || client.isCluster !== true) return [];
  const reply = await client.call('cluster', 'slots');
  return parseClusterSlots(reply);
}

module.exports = {
  crc16,
  keySlot,
  buildTlsOptions,
  buildRedisOptions,
  createClient,
  getOrCreate,
  getNodeClient,
  closeClient,
  closeAll,
  parseClusterSlots,
  findSlotOwner,
  getTopology,
  explainTlsError,
  explainClusterFailure,
  probeTls,
};
