const { test } = require('node:test');
const assert = require('node:assert/strict');

const { decode, truncate, isEditable, tryFormatJson } = require('../lib/codec');

test('decode：ASCII 文本按 utf8 且可编辑', () => {
  const d = decode(Buffer.from('hello', 'utf8'));
  assert.equal(d.encoding, 'utf8');
  assert.equal(d.text, 'hello');
  assert.equal(d.hex, null);
  assert.equal(d.editable, true);
});

test('decode：中文 UTF-8 按 utf8 且可编辑', () => {
  const d = decode(Buffer.from('净流入 +12.5', 'utf8'));
  assert.equal(d.encoding, 'utf8');
  assert.equal(d.text, '净流入 +12.5');
  assert.equal(d.editable, true);
});

test('decode：二进制字节按 hex 且不可编辑', () => {
  const d = decode(Buffer.from([0x0a, 0xff, 0x08, 0x01]));
  assert.equal(d.encoding, 'hex');
  assert.equal(d.text, null);
  assert.equal(d.hex, '0aff0801');
  assert.equal(d.editable, false);
});

test('decode：空 Buffer 为 utf8 空串', () => {
  const d = decode(Buffer.alloc(0));
  assert.equal(d.encoding, 'utf8');
  assert.equal(d.text, '');
  assert.equal(d.editable, true);
});

test('decode：含 NUL 控制字符按 hex 且不可编辑', () => {
  const d = decode(Buffer.from('a\u0000b', 'utf8'));
  assert.equal(d.encoding, 'hex');
  assert.equal(d.editable, false);
});

test('truncate：等长及以内不截断', () => {
  const buf = Buffer.from('12345');
  assert.deepEqual(truncate(buf, 5), { buf, truncated: false });
  assert.deepEqual(truncate(buf, 10), { buf, truncated: false });
});

test('truncate：超长按字节截断', () => {
  const buf = Buffer.alloc(100, 0x61);
  const r = truncate(buf, 10);
  assert.equal(r.truncated, true);
  assert.equal(r.buf.length, 10);
});

test('truncate：截断点落在多字节字符中间时回退到字符边界', () => {
  const buf = Buffer.from('中文字符', 'utf8'); // 12 字节
  const r = truncate(buf, 4); // 第 4 字节在“中”与“文”之间
  assert.equal(r.truncated, true);
  assert.equal(r.buf.toString('utf8'), '中');
  assert.equal(r.buf.length, 3);
});

test('isEditable：仅接受 editable 为真的解码结果', () => {
  assert.equal(isEditable({ editable: true }), true);
  assert.equal(isEditable({ editable: false }), false);
  assert.equal(isEditable(null), false);
});

test('tryFormatJson：合法 JSON 返回缩进文本，非法返回 null', () => {
  assert.equal(tryFormatJson('{"b":1,"a":[2,3]}'), JSON.stringify({ b: 1, a: [2, 3] }, null, 2));
  assert.equal(tryFormatJson('not-json'), null);
});
