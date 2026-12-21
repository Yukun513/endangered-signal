// Grep a DSH session.v4.jsonl.zstd (multi-frame) for a pattern; print matching events compactly.
// Usage: node grep_session.js <path> <pattern> [contextChars]
const fs = require('fs')
const zlib = require('zlib')

const file = process.argv[2]
const pattern = new RegExp(process.argv[3], 'i')
const ctx = Number(process.argv[4] || 220)
const buf = fs.readFileSync(file)
const magic = Buffer.from([0x28, 0xb5, 0x2f, 0xfd])
const starts = []
let p = 0
while ((p = buf.indexOf(magic, p)) !== -1) {
  starts.push(p)
  p += 4
}
const raw = starts
  .map((s, i) => zlib.zstdDecompressSync(buf.subarray(s, i + 1 < starts.length ? starts[i + 1] : buf.length)).toString('utf8'))
  .join('')
const lines = raw.split('\n').filter((l) => l.trim() !== '')

function local(ms) {
  if (!ms) return ''
  return new Date(Number(ms)).toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' })
}

let hits = 0
for (const line of lines) {
  if (!pattern.test(line)) continue
  hits += 1
  let e = {}
  try {
    e = JSON.parse(line)
  } catch {
    continue
  }
  const s = JSON.stringify(e)
  const m = s.match(pattern)
  const at = m ? Math.max(0, m.index - ctx) : 0
  console.log(`--- ${local(e.time)} ${e.type}`)
  console.log(s.slice(at, at + ctx * 2).replace(/\\n/g, ' ⏎ '))
}
console.log('hits:', hits, 'of', lines.length, 'events')
