import { describe, expect, it } from 'vitest'

import { formatDuration } from './utils'

describe('formatDuration', () => {
  it("shows the traces API's ready-made string as is", () => {
    expect(formatDuration('150ms')).toBe('150ms')
    expect(formatDuration('1.50s')).toBe('1.50s')
  })

  it('reads a number as seconds', () => {
    expect(formatDuration(0.0004)).toBe('<1ms')
    expect(formatDuration(0.25)).toBe('250ms')
    expect(formatDuration(2)).toBe('2.00s')
  })

  it('shows - when missing', () => {
    expect(formatDuration(null)).toBe('-')
    expect(formatDuration(undefined)).toBe('-')
    expect(formatDuration('')).toBe('-')
  })
})
