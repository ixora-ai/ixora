import type { ImageData } from '@/types/os'
import { mediaSource } from '@/lib/inlineMedia'
import MediaLink from './MediaLink'

/** Props for the Images multimedia component */
interface ImagesProps {
  /** Array of image data objects containing URL and optional alt text */
  images: ImageData[]
}

/**
 * Images
 *
 * Renders image attachments from an agent message. Displays each image as a
 * native `<img>` element with `object-fit: contain` and a 400px max height.
 *
 * Only a base64 data URI renders inline; an http(s) URL renders as a link
 * (`mediaSource`), so the browser fetches nothing an agent names on its own.
 *
 * Returns `null` if the `images` array is empty.
 */
const Images = ({ images }: ImagesProps) => {
  if (!images || images.length === 0) return null
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
      {images.map((img, i) => {
        const label = img.revised_prompt || `Image ${i + 1}`
        const source = mediaSource(img.url)
        if (source === 'link') return <MediaLink key={i} url={img.url} label={label} />
        if (!source) return null
        return (
          <img
            key={i}
            src={img.url}
            alt={label}
            style={{
              maxWidth: '100%',
              maxHeight: '400px',
              objectFit: 'contain',
              borderRadius: '4px'
            }}
          />
        )
      })}
    </div>
  )
}

export default Images
