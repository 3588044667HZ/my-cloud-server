/* 文本解码：utf-8 严格优先 → gb18030 严格 → utf-8 替换字符兜底。 */

export function decodeBytes(input) {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input)
  if (!bytes.length) return ''
  const encodings = ['utf-8', 'gb18030']
  for (const enc of encodings) {
    try {
      return new TextDecoder(enc, { fatal: true }).decode(bytes)
    } catch {
      // 尝试下一个编码
    }
  }
  try {
    return new TextDecoder('utf-8').decode(bytes)
  } catch {
    // 极旧环境无 TextDecoder 时的最后兜底
    let out = ''
    const step = 0x8000
    for (let i = 0; i < bytes.length; i += step) {
      out += String.fromCharCode.apply(null, bytes.subarray(i, i + step))
    }
    return out
  }
}
