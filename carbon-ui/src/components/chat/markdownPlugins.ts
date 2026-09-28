import type { Options } from 'react-markdown'
import rehypeRaw from 'rehype-raw'
import rehypeSanitize, { defaultSchema } from 'rehype-sanitize'

interface HastNode {
  type: string
  tagName?: string
  properties?: Record<string, unknown>
  children?: HastNode[]
  value?: string
}

/**
 * Agent output must not make the browser fetch anything on its own: a
 * prompt-injected agent could put conversation data in an image URL. Each
 * image becomes a link to its source, labelled with its alt text, so it loads
 * only on a click. Runs before the sanitizer, which then checks the link.
 */
function rehypeImagesAsLinks() {
  return (tree: HastNode) => imagesToLinks(tree)
}

function imagesToLinks(node: HastNode): void {
  node.children = node.children?.map((child) => {
    if (child.type !== 'element') return child
    if (child.tagName !== 'img') {
      imagesToLinks(child)
      return child
    }
    const src = String(child.properties?.src ?? '')
    const text: HastNode = {
      type: 'text',
      value: String(child.properties?.alt || src || 'image')
    }
    return src
      ? { type: 'element', tagName: 'a', properties: { href: src }, children: [text] }
      : text
  })
}

/**
 * GitHub's schema without the elements that load a URL on their own: `img`,
 * and `picture` / `source` (whose `srcset` the default schema passes
 * unchecked). It already drops `style`, `video`, `audio`, and `iframe`.
 */
const schema = {
  ...defaultSchema,
  tagNames: defaultSchema.tagNames?.filter(
    (tag) => !['img', 'picture', 'source'].includes(tag)
  )
}

/** Raw HTML is parsed, images become links, then everything is sanitized. */
export const rehypePlugins: Options['rehypePlugins'] = [
  rehypeRaw,
  rehypeImagesAsLinks,
  [rehypeSanitize, schema]
]
