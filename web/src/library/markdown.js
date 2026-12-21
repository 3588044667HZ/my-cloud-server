/* 安全 Markdown 渲染：先对全部原始文本做 HTML 转义，再做受限的块级/行内转换。
   不支持原始 HTML，链接仅允许 http/https。输出可安全用于 v-html。 */

export function escapeHtml(input) {
  return String(input ?? '')
    .replace(/\u0000/g, '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

const RE_FENCE = /^\s*```/
const RE_FENCE_CLOSE = /^\s*```\s*$/
const RE_HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/
const RE_HR = /^\s{0,3}((\*\s*){3,}|(-\s*){3,}|(_\s*){3,})$/
const RE_UL = /^\s{0,3}[-*+]\s+(.*)$/
const RE_OL = /^\s{0,3}\d+[.)]\s+(.*)$/
const RE_QUOTE = /^\s{0,3}>\s?(.*)$/

function renderInline(raw) {
  const escaped = escapeHtml(raw)
  const codes = []
  let out = escaped.replace(/`([^`\n]+)`/g, (_, code) => {
    codes.push(`<code>${code}</code>`)
    return `\u0000C${codes.length - 1}\u0000`
  })
  // 链接：仅允许 http/https（转义后 URL 中的引号/尖括号已是实体，不会逃逸属性）
  out = out.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
    return `<a href="${url}" target="_blank" rel="noopener noreferrer nofollow">${label}</a>`
  })
  out = out.replace(/\*\*([^*\n]+?)\*\*/g, '<strong>$1</strong>')
  out = out.replace(/__([^_\n]+?)__/g, '<strong>$1</strong>')
  out = out.replace(/\*([^*\n]+?)\*/g, '<em>$1</em>')
  out = out.replace(/\u0000C(\d+)\u0000/g, (_, i) => codes[Number(i)] || '')
  return out
}

function isBlockStart(line) {
  return (
    !line.trim() ||
    RE_FENCE.test(line) ||
    RE_HEADING.test(line) ||
    RE_HR.test(line) ||
    /^\s{0,3}>/.test(line) ||
    RE_UL.test(line) ||
    RE_OL.test(line)
  )
}

export function renderMarkdown(source) {
  const lines = String(source ?? '').replace(/\r\n?/g, '\n').split('\n')
  const html = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i++
      continue
    }
    if (RE_FENCE.test(line)) {
      const buf = []
      i++
      while (i < lines.length && !RE_FENCE_CLOSE.test(lines[i])) {
        buf.push(lines[i])
        i++
      }
      if (i < lines.length) i++
      html.push(`<pre><code>${escapeHtml(buf.join('\n'))}</code></pre>`)
      continue
    }
    const h = line.match(RE_HEADING)
    if (h) {
      const level = h[1].length
      html.push(`<h${level}>${renderInline(h[2])}</h${level}>`)
      i++
      continue
    }
    if (RE_HR.test(line)) {
      html.push('<hr />')
      i++
      continue
    }
    if (/^\s{0,3}>/.test(line)) {
      const buf = []
      while (i < lines.length && /^\s{0,3}>/.test(lines[i])) {
        const m = lines[i].match(RE_QUOTE)
        buf.push(m ? m[1] : '')
        i++
      }
      const inner = buf
        .map((l) => (l.trim() ? `<p>${renderInline(l)}</p>` : ''))
        .join('')
      html.push(`<blockquote>${inner}</blockquote>`)
      continue
    }
    if (RE_UL.test(line)) {
      const items = []
      while (i < lines.length && RE_UL.test(lines[i])) {
        const m = lines[i].match(RE_UL)
        items.push(`<li>${renderInline(m ? m[1] : '')}</li>`)
        i++
      }
      html.push(`<ul>${items.join('')}</ul>`)
      continue
    }
    if (RE_OL.test(line)) {
      const items = []
      while (i < lines.length && RE_OL.test(lines[i])) {
        const m = lines[i].match(RE_OL)
        items.push(`<li>${renderInline(m ? m[1] : '')}</li>`)
        i++
      }
      html.push(`<ol>${items.join('')}</ol>`)
      continue
    }
    const para = []
    while (i < lines.length && !isBlockStart(lines[i])) {
      para.push(renderInline(lines[i]))
      i++
    }
    if (para.length) {
      html.push(`<p>${para.join('<br />')}</p>`)
    } else {
      // 兜底：避免异常行导致死循环
      i++
    }
  }
  return html.join('\n')
}
