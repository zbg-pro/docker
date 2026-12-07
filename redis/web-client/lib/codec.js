const DEFAULT_MAX_BYTES = 65536;

function toBuffer(value) {
  if (Buffer.isBuffer(value)) return value;
  if (value === null || value === undefined) return Buffer.alloc(0);
  return Buffer.from(String(value), 'utf8');
}

function decode(value) {
  const buf = toBuffer(value);
  const text = buf.toString('utf8');
  // 往返相等 + 无 NUL：双向验证是合法 UTF-8 文本
  const valid = Buffer.from(text, 'utf8').equals(buf) && !text.includes('\u0000');
  if (valid) return { encoding: 'utf8', text, hex: null, editable: true };
  return { encoding: 'hex', text: null, hex: buf.toString('hex'), editable: false };
}

function truncate(value, maxBytes = DEFAULT_MAX_BYTES) {
  const buf = toBuffer(value);
  if (buf.length <= maxBytes) return { buf, truncated: false };
  let end = maxBytes;
  // 截断点落在 UTF-8 多字节字符中间时，回退到字符起始边界
  while (end > 0 && (buf[end] & 0xc0) === 0x80) end -= 1;
  return { buf: buf.subarray(0, end), truncated: true };
}

function isEditable(decoded) {
  return Boolean(decoded && decoded.editable);
}

function tryFormatJson(text) {
  if (typeof text !== 'string' || !text.trim()) return null;
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return null;
  }
}

module.exports = { decode, truncate, isEditable, tryFormatJson, DEFAULT_MAX_BYTES };
