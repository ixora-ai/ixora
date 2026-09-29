/**
 * How agent media at `url` renders. Only data the message already carries
 * (`data:`, `blob:`) loads inline. A remote URL could carry conversation data
 * out, so an http(s) URL renders as a link, fetched only on a click; anything
 * else renders nothing.
 */
export function mediaSource(url: string): 'inline' | 'link' | null {
  const value = url.trim()
  if (/^(data|blob):/i.test(value)) return 'inline'
  if (/^https?:\/\//i.test(value)) return 'link'
  return null
}
