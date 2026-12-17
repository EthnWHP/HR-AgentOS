import type { Evaluation } from '../src/api/types'

function crc32(data: Uint8Array) {
  let crc = 0xffffffff
  for (const byte of data) {
    crc ^= byte
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0)
  }
  return (crc ^ 0xffffffff) >>> 0
}

// 演示只打包合成文本。使用 ZIP 的存储模式，无须压缩库或访问外部服务。
export function resumeZip(rows: readonly Evaluation[]): Response {
  const encoder = new TextEncoder()
  const files: BlobPart[] = []
  const directory: BlobPart[] = []
  let offset = 0
  let directorySize = 0
  for (const [index, row] of rows.entries()) {
    const person = row.candidate_name.replace(/[^\p{L}\p{N}_-]/gu, '').slice(0, 64) || '候选人'
    const name = encoder.encode(`${String(index + 1).padStart(2, '0')}_${person}.txt`)
    const content = encoder.encode(row.resume_text)
    const local = new DataView(new ArrayBuffer(30))
    local.setUint32(0, 0x04034b50, true)
    local.setUint16(4, 20, true)
    local.setUint16(6, 0x0800, true) // UTF-8 文件名
    local.setUint16(12, 0x0021, true) // DOS 日期起点 1980-01-01
    local.setUint32(14, crc32(content), true)
    local.setUint32(18, content.length, true)
    local.setUint32(22, content.length, true)
    local.setUint16(26, name.length, true)
    files.push(local.buffer, name, content)

    const entry = new DataView(new ArrayBuffer(46))
    entry.setUint32(0, 0x02014b50, true)
    entry.setUint16(4, 20, true)
    // 目录项从版本要求到额外字段长度，与本地文件头完全相同。
    new Uint8Array(entry.buffer).set(new Uint8Array(local.buffer, 4), 6)
    entry.setUint32(42, offset, true)
    directory.push(entry.buffer, name)
    offset += local.byteLength + name.length + content.length
    directorySize += entry.byteLength + name.length
  }
  const end = new DataView(new ArrayBuffer(22))
  end.setUint32(0, 0x06054b50, true)
  end.setUint16(8, rows.length, true)
  end.setUint16(10, rows.length, true)
  end.setUint32(12, directorySize, true)
  end.setUint32(16, offset, true)
  return new Response(new Blob([...files, ...directory, end.buffer], { type: 'application/zip' }), {
    headers: { 'Content-Disposition': 'attachment; filename="resumes.zip"' },
  })
}
