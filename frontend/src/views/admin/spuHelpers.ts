export function kbDocStatusText(s: any) {
  return ({ uploading: '上传中', parsing: '解析中', indexing: '入库中', ready: '就绪', error: '失败' } as Record<string, string>)[s] || s || '未知'
}

export function kbDocStatusTag(s: any) {
  return ({ ready: 'success', error: 'danger', parsing: 'warning', indexing: 'primary', uploading: 'info' } as Record<string, string>)[s] || 'info'
}

export function humanFileSize(n: any) {
  if (!n) return '0 B'
  const u = ['B', 'KB', 'MB', 'GB']
  let i = 0
  n = Number(n)
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++ }
  return n.toFixed(i > 0 ? 1 : 0) + ' ' + u[i]
}

export function fmtTime(v: any) {
  return v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : ''
}
