/* 资料库文件元信息辅助：扩展名、预览类型、时间格式化。 */

export function extOf(file) {
  if (!file) return ''
  let ext = String(file.ext || '').trim().toLowerCase().replace(/^\.+/, '')
  if (!ext) {
    const name = String(file.name || '')
    const idx = name.lastIndexOf('.')
    if (idx > 0 && idx < name.length - 1) ext = name.slice(idx + 1).toLowerCase()
  }
  return ext
}

export function previewKindOf(file) {
  if (!file) return 'download'
  const pk = String(file.previewKind || '').toLowerCase()
  if (pk === 'pdf' || pk === 'text' || pk === 'markdown' || pk === 'download') return pk
  const ext = extOf(file)
  if (ext === 'pdf') return 'pdf'
  if (ext === 'txt') return 'text'
  if (ext === 'md' || ext === 'markdown') return 'markdown'
  return 'download'
}

function pad(n) {
  return String(n).padStart(2, '0')
}

export function fmtTime(value) {
  if (!value) return '-'
  const raw = String(value)
  const normalized = raw.includes('T') ? raw : raw.replace(' ', 'T')
  const d = new Date(normalized)
  if (Number.isNaN(d.getTime())) return raw.replace('T', ' ').slice(0, 16)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function errorText(e, fallback) {
  if (!e) return fallback
  if (e.message === 'unauthorized') return '登录已失效，请重新配对'
  return e.message || fallback
}
