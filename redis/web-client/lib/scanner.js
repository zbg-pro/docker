const crypto = require('node:crypto');

const SESSION_TTL_MS = 10 * 60 * 1000;

function nodeKey(node) {
  return `${node.host}:${node.port}`;
}

function toKey(value) {
  return Buffer.isBuffer(value) ? value.toString('utf8') : String(value);
}

function createScanner({ now = Date.now, sessionTtlMs = SESSION_TTL_MS, seenLimit = 400000 } = {}) {
  const sessions = new Map();

  function cleanup() {
    const current = now();
    for (const [id, session] of sessions) {
      if (current - session.lastUsedAt > sessionTtlMs) sessions.delete(id);
    }
  }

  return {
    start({ nodes, pattern = '', count, connId }) {
      cleanup();
      // 同一连接重复刷新会替换旧会话，避免 seen 在旧会话里无上限累积
      if (connId) {
        for (const [id, session] of sessions) {
          if (session.connId === connId) sessions.delete(id);
        }
      }
      const cursors = new Map();
      const doneNodes = new Set();
      for (const node of nodes) cursors.set(nodeKey(node), '0');
      const sessionId = crypto.randomUUID();
      sessions.set(sessionId, {
        connId: connId || null,
        nodeKeys: new Set(cursors.keys()),
        cursors,
        doneNodes,
        pattern: pattern || '',
        seen: new Set(),
        seenLimited: false,
        pending: [],
        createdAt: now(),
        lastUsedAt: now(),
      });
      return { sessionId };
    },

    async page(sessionId, { clients, count, connId, maxRounds = 100, scanCount = 10000 }) {
      cleanup();
      const session = sessions.get(sessionId);
      if (!session) {
        throw Object.assign(new Error('扫描会话已过期，请重新刷新'), { status: 404 });
      }
      if (connId && session.connId && connId !== session.connId) {
        throw Object.assign(new Error('扫描会话不属于当前连接，请刷新后重试'), { status: 409 });
      }
      const currentNodes = new Set((clients || []).map((item) => nodeKey(item.node)));
      for (const nk of session.nodeKeys) {
        if (!currentNodes.has(nk)) {
          throw Object.assign(
            new Error(`扫描会话已失效：节点 ${nk} 不在当前拓扑中（拓扑变化或节点掉线），请刷新后重试`),
            { status: 409 }
          );
        }
      }

      const keys = [];
      const errors = [];

      // 上一页单轮 SCAN 命中过多时多出来的 key 先出队，保证大 COUNT 下不丢 key
      while (session.pending.length > 0 && keys.length < count) {
        keys.push(session.pending.shift());
      }
      if (keys.length >= count) {
        session.lastUsedAt = now();
        return { keys, done: false, errors, dedupeLimited: session.seenLimited, scannedRounds: 0 };
      }

      const results = await Promise.all(
        (clients || []).map(async (entry) => {
          const { node, client } = entry;
          const nk = nodeKey(node);
          if (!session.cursors.has(nk) || session.doneNodes.has(nk)) {
            return { nk, skipped: true, rounds: 0 };
          }
          if (!client) {
            return { nk, error: new Error(entry.error || `节点 ${nk} 连接不可达，未建立连接`), rounds: 0 };
          }
          // 页内循环扫描：稀疏 pattern（如 pnl:netflow:* 只占 0.001%）也能在
          // 单次请求内推进足够远，而不是每页只扫一小批、翻几千页都找不到。
          const found = [];
          let cursor = session.cursors.get(nk);
          let rounds = 0;
          try {
            const scan = client.scanBuffer ? client.scanBuffer.bind(client) : client.scan.bind(client);
            while (rounds < maxRounds) {
              const [nextCursor, batch] = await scan(
                cursor,
                'MATCH',
                session.pattern || '*',
                'COUNT',
                String(scanCount)
              );
              rounds += 1;
              cursor = String(nextCursor);
              for (const raw of batch || []) found.push(raw);
              if (cursor === '0') break;
              if (keys.length + session.pending.length + found.length >= count) break;
            }
            return { nk, keys: found, nextCursor: cursor, rounds };
          } catch (err) {
            return { nk, error: err, rounds };
          }
        })
      );

      let scannedRounds = 0;
      for (const result of results) {
        scannedRounds += result.rounds || 0;
        if (result.skipped) continue;
        if (result.error) {
          errors.push({ node: result.nk, message: result.error.message });
          session.doneNodes.add(result.nk);
          continue;
        }
        session.cursors.set(result.nk, result.nextCursor);
        if (result.nextCursor === '0') session.doneNodes.add(result.nk);
        for (const raw of result.keys) {
          const key = toKey(raw);
          if (!key) continue;
          if (!session.seenLimited) {
            if (session.seen.size >= seenLimit) {
              session.seenLimited = true;
            } else if (session.seen.has(key)) {
              continue;
            } else {
              session.seen.add(key);
            }
          }
          session.pending.push(key);
        }
      }

      while (session.pending.length > 0 && keys.length < count) {
        keys.push(session.pending.shift());
      }

      session.lastUsedAt = now();
      const allNodesDone = [...session.cursors.keys()].every((nk) => session.doneNodes.has(nk));
      const done = allNodesDone && session.pending.length === 0;
      if (done) sessions.delete(sessionId);
      return { keys, done, errors, dedupeLimited: session.seenLimited, scannedRounds };
    },
  };
}

module.exports = { createScanner };
