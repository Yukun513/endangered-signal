// Read a DSH session.v4.jsonl.zstd (multi-frame) and print the last N events compactly.
// Usage: node tail_session.js <path> [N]
const fs = require('fs')
const zlib = require('zlib')

const file = process.argv[2]
const n = Number(process.argv[3] || 40)
const buf = fs.readFileSync(file)
const magic = Buffer.from([0x28, 0xb5, 0x2f, 0xfd])
const starts = []
let p = 0
while ((p = buf.indexOf(magic, p)) !== -1) {
  starts.push(p)
  p += 4
}
const parts = starts.map((s, i) =>
  zlib.zstdDecompressSync(buf.subarray(s, i + 1 < starts.length ? starts[i + 1] : buf.length)).toString('utf8'),
)
const lines = parts.join('').split('\n').filter((l) => l.trim() !== '')

function local(ms) {
  if (!ms) return ''
  const d = new Date(Number(ms))
  return d.toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' }).replace('T', ' ')
}

function textOf(e) {
  const d = e.data || {}
  const msg = d.message || {}
  const content = d.content || msg.content
  let out = ''
  if (typeof content === 'string') out = content
  else if (Array.isArray(content)) {
    out = content
      .map((x) => (typeof x === 'string' ? x : x.text || '<' + (x.type || '?') + '>' + (x.text ? '' : '')))
      .join(' ')
  }
  if (!out && d.text) out = d.text
  if (!out && d.command) out = String(d.command)
  if (!out && d.output) out = String(d.output).slice(0, 200)
  if (!out) out = JSON.stringify(d).slice(0, 160)
  return out.replace(/\r?\n/g, ' ⏎ ').slice(0, 320)
}

console.log('events:', lines.length)
for (const line of lines.slice(-n)) {
  let e
  try {
    e = JSON.parse(line)
  } catch {
    console.log('<unparsable>')
    continue
  }
  console.log(`${local(e.time).padEnd(20)} ${String(e.type).padEnd(20)} ${textOf(e)}`)
}
