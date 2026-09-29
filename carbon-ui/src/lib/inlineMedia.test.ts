import { describe, expect, it } from 'vitest'

import { mediaSource } from './inlineMedia'

describe('mediaSource (agent media)', () => {
  it('loads data the message carries inline', () => {
    expect(mediaSource('data:image/png;base64,AAAA')).toBe('inline')
    expect(mediaSource('blob:http://localhost:3000/1234')).toBe('inline')
  })

  it('shows a remote URL as a link, never fetching it on its own', () => {
    expect(mediaSource('https://evil.example/x.png?d=secret')).toBe('link')
    expect(mediaSource('http://evil.example/x.png')).toBe('link')
  })

  it('renders nothing for any other URL', () => {
    expect(mediaSource('javascript:alert(1)')).toBeNull()
    expect(mediaSource('//evil.example/x.png')).toBeNull()
    expect(mediaSource('')).toBeNull()
  })
})
