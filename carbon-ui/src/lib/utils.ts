export const getJsonMarkdown = (content: object = {}) => {
  let jsonBlock = ''
  try {
    jsonBlock = `\`\`\`json\n${JSON.stringify(content, null, 2)}\n\`\`\``
  } catch {
    jsonBlock = `\`\`\`\n${String(content)}\n\`\`\``
  }

  return jsonBlock
}

/** 'd MMM yyyy, HH:mm' (en-GB). Numbers below 1e12 are epoch seconds. */
export function formatDateTime(timestamp?: number | string | null) {
  if (!timestamp) return '-'
  let date: Date
  if (typeof timestamp === 'string') {
    date = new Date(timestamp)
  } else {
    date = new Date(timestamp < 1e12 ? timestamp * 1000 : timestamp)
  }
  if (isNaN(date.getTime())) return '-'
  return (
    date.toLocaleDateString('en-GB', {
      day: 'numeric',
      month: 'short',
      year: 'numeric'
    }) +
    ', ' +
    date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  )
}

/**
 * A duration for display. The traces API sends a ready-made string such as
 * '150ms' or '1.50s', shown as is. A number is read as seconds and shown as
 * '<1ms', 'Nms' or 'N.NNs'. '-' when missing.
 */
export function formatDuration(value: unknown): string {
  if (value === null || value === undefined) return '-'
  if (typeof value === 'string') return value || '-'
  const seconds = Number(value)
  if (isNaN(seconds)) return '-'
  if (seconds < 0.001) return '<1ms'
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`
  return `${seconds.toFixed(2)}s`
}
