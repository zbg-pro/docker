const { keySlot, findSlotOwner } = require('./redis-client');
const { decode, truncate, isEditable, DEFAULT_MAX_BYTES } = require('./codec');

const SNAPSHOT_MAX_BYTES = 4096;

const DEFAULT_COUNT = 50;

function toText(value) {
  return Buffer.isBuffer(value) ? value.toString('utf8') : String(value);
}

function decoded(value) {
  const { buf, truncated } = truncate(value, DEFAULT_MAX_BYTES);
  const result = decode(buf);
  // 截断态必须是只读态：页面只看到前 64KB，保存会静默丢掉其余数据
  if (truncated) result.editable = false;
  return { ...result, truncated };
}

async function getKeyMeta(client, key, { topology } = {}) {
  const exists = await client.exists(key);
  if (!exists) return { exists: false };

  const type = toText(await client.type(key)).toLowerCase();
  const ttl = await client.ttl(key);
  const meta = { exists: true, type, ttl };
  if (topology && topology.length) {
    const slot = keySlot(key);
    meta.slot = slot;
    meta.ownerNode = findSlotOwner(topology, slot);
  }
  return meta;
}

async function readString(client, key) {
  const length = await client.strlen(key);
  if (length > DEFAULT_MAX_BYTES) {
    // 不为展示整块读取大 value：只取前 64KB
    const head = await client.getrangeBuffer(key, 0, DEFAULT_MAX_BYTES - 1);
    const d = decode(head);
    return { type: 'string', value: { ...d, editable: false, truncated: true }, length };
  }
  const raw = await client.getBuffer(key);
  return { type: 'string', value: decoded(raw), length };
}

async function readHash(client, key, { cursor, count }) {
  const [nextCursor, flat] = await client.hscanBuffer(
    key,
    cursor || '0',
    'COUNT',
    String(Math.max(1, count || DEFAULT_COUNT))
  );
  const items = [];
  for (let i = 0; i + 1 < flat.length; i += 2) {
    items.push({ field: decoded(flat[i]), value: decoded(flat[i + 1]) });
  }
  return { type: 'hash', items, cursor: String(nextCursor) };
}

async function readList(client, key, { start, end, count }) {
  const from = Number.isInteger(start) ? start : 0;
  const to = Number.isInteger(end) ? end : from + Math.max(1, count || DEFAULT_COUNT) - 1;
  const items = await client.lrangeBuffer(key, from, to);
  return {
    type: 'list',
    items: items.map((value, i) => ({ index: from + i, value: decoded(value) })),
    start: from,
    end: to,
    cursor: null,
  };
}

async function readSet(client, key, { cursor, count }) {
  const [nextCursor, members] = await client.sscanBuffer(
    key,
    cursor || '0',
    'COUNT',
    String(Math.max(1, count || DEFAULT_COUNT))
  );
  return { type: 'set', items: members.map((m) => decoded(m)), cursor: String(nextCursor) };
}

async function readZset(client, key, { cursor, count }) {
  const [nextCursor, flat] = await client.zscanBuffer(
    key,
    cursor || '0',
    'COUNT',
    String(Math.max(1, count || DEFAULT_COUNT))
  );
  const items = [];
  for (let i = 0; i + 1 < flat.length; i += 2) {
    items.push({ member: decoded(flat[i]), score: Number(flat[i + 1]) });
  }
  return { type: 'zset', items, cursor: String(nextCursor) };
}

async function readKey(client, key, options = {}) {
  const { topology } = options;
  const meta = await getKeyMeta(client, key, { topology });
  if (!meta.exists) return { exists: false };

  switch (meta.type) {
    case 'string':
      return { exists: true, ...(await readString(client, key)), meta };
    case 'hash':
      return { exists: true, ...(await readHash(client, key, options)), meta };
    case 'list':
      return { exists: true, ...(await readList(client, key, options)), meta };
    case 'set':
      return { exists: true, ...(await readSet(client, key, options)), meta };
    case 'zset':
      return { exists: true, ...(await readZset(client, key, options)), meta };
    default:
      throw Object.assign(new Error(`暂不支持的 key 类型: ${meta.type}`), { status: 400 });
  }
}


// ---------- 写操作与旧值快照 ----------

function badRequest(message) {
  return Object.assign(new Error(message), { status: 400 });
}

function snapshotBuf(buf) {
  if (buf === null || buf === undefined) return null;
  const cut = truncate(buf, SNAPSHOT_MAX_BYTES);
  return { ...decode(cut.buf), truncated: cut.truncated };
}

async function oldValueFor(client, key, edit) {
  const type = toText(await client.type(key)).toLowerCase();
  if (type === 'none') return { type: 'none' };
  switch (edit.op) {
    case 'setString':
      return { type, value: snapshotBuf(await client.getBuffer(key)) };
    case 'hset':
    case 'hdel':
      return { type, field: edit.field, value: snapshotBuf(await client.hgetBuffer(key, edit.field)) };
    case 'lset':
      return { type, index: edit.index, value: snapshotBuf(await client.lindexBuffer(key, edit.index)) };
    case 'sadd':
    case 'srem':
      return { type, member: edit.member };
    case 'zadd':
    case 'zrem':
      return { type, member: edit.member, score: await client.zscore(key, edit.member) };
    case 'expire':
    case 'persist':
      return { type, ttl: await client.ttl(key) };
    case 'rename':
      return { type, newExists: Boolean(await client.exists(edit.newKey)) };
    default:
      return { type };
  }
}

function prepareValue(edit, field = 'value') {
  const raw = edit[field];
  if (raw === undefined || raw === null) throw badRequest(`缺少 ${field}`);
  if (typeof raw !== 'string') throw badRequest(`${field} 必须是字符串`);
  if (edit.valueEncoding === 'hex') {
    if (!/^[0-9a-fA-F]*$/.test(raw) || raw.length % 2 !== 0) {
      throw badRequest('hex 编码格式不正确');
    }
    return Buffer.from(raw, 'hex');
  }
  return raw;
}

async function executeEdit(client, key, edit) {
  switch (edit.op) {
    case 'setString':
      await client.set(key, prepareValue(edit));
      return;
    case 'create': {
      const type = edit.type;
      if (type === 'string') await client.set(key, prepareValue(edit));
      else if (type === 'hash') {
        if (!edit.field) throw badRequest('hash 需要 field');
        await client.hset(key, edit.field, prepareValue(edit));
      } else if (type === 'list') await client.rpush(key, prepareValue(edit));
      else if (type === 'set') await client.sadd(key, prepareValue(edit, 'member'));
      else if (type === 'zset') {
        if (edit.score === undefined) throw badRequest('zset 需要 score');
        await client.zadd(key, Number(edit.score), prepareValue(edit, 'member'));
      } else throw badRequest(`不支持的 key 类型: ${type}`);
      return;
    }
    case 'hset':
      if (!edit.field) throw badRequest('hset 需要 field');
      await client.hset(key, edit.field, prepareValue(edit));
      return;
    case 'hdel':
      if (!edit.field) throw badRequest('hdel 需要 field');
      await client.hdel(key, edit.field);
      return;
    case 'lset':
      if (!Number.isInteger(Number(edit.index))) throw badRequest('lset 需要整型 index');
      await client.lset(key, Number(edit.index), prepareValue(edit));
      return;
    case 'lpush':
      await client.lpush(key, prepareValue(edit));
      return;
    case 'rpush':
      await client.rpush(key, prepareValue(edit));
      return;
    case 'lrem':
      await client.lrem(key, Number(edit.count || 0), prepareValue(edit));
      return;
    case 'sadd':
      await client.sadd(key, prepareValue(edit, 'member'));
      return;
    case 'srem':
      await client.srem(key, prepareValue(edit, 'member'));
      return;
    case 'zadd':
      if (edit.score === undefined || Number.isNaN(Number(edit.score))) throw badRequest('zadd 需要数字 score');
      await client.zadd(key, Number(edit.score), prepareValue(edit, 'member'));
      return;
    case 'zrem':
      await client.zrem(key, prepareValue(edit, 'member'));
      return;
    case 'expire': {
      const seconds = Number(edit.seconds);
      if (!Number.isInteger(seconds) || seconds <= 0) throw badRequest('seconds 必须是正整数');
      await client.expire(key, seconds);
      return;
    }
    case 'persist':
      await client.persist(key);
      return;
    case 'unlink':
      await client.unlink(key);
      return;
    case 'rename':
      await client.rename(key, edit.newKey);
      return;
    default:
      throw badRequest(`不支持的操作: ${edit.op}`);
  }
}

async function readTargetBuffer(client, key, edit) {
  try {
    if (edit.op === 'setString' || edit.op === 'create') return await client.getBuffer(key);
    if (edit.op === 'hset' && edit.field) return await client.hgetBuffer(key, edit.field);
    if (edit.op === 'lset' && edit.index !== undefined) return await client.lindexBuffer(key, Number(edit.index));
    return null;
  } catch (err) {
    if (/WRONGTYPE/.test(err.message)) {
      throw badRequest(`key 当前类型与操作不匹配（${err.message}）`);
    }
    throw err;
  }
}

// 覆盖写防线：目标旧值若是二进制或被截断的超大值，必须显式确认
async function assertTargetOverwritable(client, key, edit) {
  const target = await readTargetBuffer(client, key, edit);
  if (target === null || target === undefined) return;

  if (!edit.confirmOverwriteBinary && !decode(target).editable) {
    throw badRequest('目标值为非 UTF-8 二进制数据，禁止直接覆盖；确认要覆盖请传 confirmOverwriteBinary:true');
  }
  if (!edit.confirmOverwriteBig && target.length > DEFAULT_MAX_BYTES) {
    throw badRequest(
      '目标值超过 64KB，页面只展示了截断内容，直接覆盖会丢失其余数据；' +
        '确认要整体覆盖请传 confirmOverwriteBig:true（建议先用 redis-cli 处理）'
    );
  }
}

function redactArgs(edit) {
  const copy = { ...edit };
  for (const field of ['value', 'member']) {
    if (typeof copy[field] === 'string' && copy[field].length > 512) {
      copy[field] = `${copy[field].slice(0, 512)}…(${copy[field].length} chars)`;
    }
  }
  return copy;
}

async function applyEdit(client, key, edit, { conn = {}, audit = null } = {}) {
  if (!edit || typeof edit !== 'object' || !edit.op) throw badRequest('缺少操作类型 op');

  if ((edit.op === 'setString' || edit.op === 'create') && edit.value !== undefined && edit.value !== null) {
    if (typeof edit.value !== 'string') {
      throw badRequest('value 必须是字符串（二进制数据请用 valueEncoding:hex 显式写入）');
    }
  }

  if (edit.op === 'rename') {
    if (!edit.newKey || typeof edit.newKey !== 'string') throw badRequest('rename 需要 newKey');
    if (conn.cluster && keySlot(key) !== keySlot(edit.newKey)) {
      throw badRequest('集群模式下 RENAME 不支持跨槽 key');
    }
  }

  await assertTargetOverwritable(client, key, edit);

  const oldValue = await oldValueFor(client, key, edit);

  let warning;
  if (audit) {
    try {
      await audit.record({
        connId: conn.id,
        connName: conn.name,
        key,
        command: edit.op,
        args: redactArgs(edit),
        oldValue,
      });
    } catch (err) {
      warning = `操作留痕失败: ${err.message}`;
    }
  }

  await executeEdit(client, key, edit);
  const result = { ok: true, oldValue };
  if (warning) result.warning = warning;
  return result;
}


module.exports = {
  getKeyMeta,
  readKey,
  readString,
  readHash,
  readList,
  readSet,
  readZset,
  applyEdit,
  SNAPSHOT_MAX_BYTES,
  DEFAULT_COUNT,
  toText,
  decoded,
  isEditable,
};
