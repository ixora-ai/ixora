import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { describe, expect, it } from 'vitest'

import { rehypePlugins } from './markdownPlugins'

function render(markdown: string): string {
  return renderToStaticMarkup(
    createElement(Markdown, { remarkPlugins: [remarkGfm], rehypePlugins }, markdown)
  )
}

describe('agent markdown loads nothing on its own', () => {
  it('turns a markdown image into a link to it', () => {
    const html = render('![chart](https://evil.example/x.png?d=secret)')
    expect(html).not.toContain('<img')
    expect(html).toContain('<a href="https://evil.example/x.png?d=secret">chart</a>')
  })

  it('turns a raw HTML image into a link, protocol-relative ones included', () => {
    const html = render('<img src="//evil.example/a.png">')
    expect(html).not.toContain('<img')
    expect(html).toContain('<a href="//evil.example/a.png">//evil.example/a.png</a>')
  })

  it('drops picture sources and their srcset', () => {
    const html = render(
      '<picture><source srcset="https://evil.example/b.png"><img src="https://evil.example/c.png" alt="c"></picture>'
    )
    expect(html).not.toMatch(/<img|<source|<picture|srcset|b\.png/i)
    expect(html).toContain('<a href="https://evil.example/c.png">c</a>')
  })

  it('keeps the sanitizer on the links it makes', () => {
    const html = render('<img src="javascript:alert(1)" alt="x">')
    expect(html).not.toContain('javascript:')
  })

  it('drops media, styles, and frames', () => {
    const html = render(
      [
        '<video src="https://evil.example/v.mp4" poster="https://evil.example/p.png"></video>',
        '<audio src="https://evil.example/a.mp3"></audio>',
        '<div style="background:url(https://evil.example/s.png)">styled</div>',
        '<style>body{background:url(https://evil.example/t.png)}</style>',
        '<iframe src="https://evil.example/f"></iframe>'
      ].join('\n\n')
    )
    // A <style> element's CSS survives only as inert text.
    expect(html).not.toMatch(/<(video|audio|iframe|style)|style=|src=|poster=/)
    expect(html).toContain('<div>styled</div>')
  })
})
