import type { ImageData } from '@/types/os'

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
 * Supports both direct URL strings and base64 data URIs (as provided by
 * AgentOS multimedia responses).
 *
 * Returns `null` if the `images` array is empty.
 */
const Images = ({ images }: ImagesProps) => {
  if (!images || images.length === 0) return null
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
      {images.map((img, i) => (
        <img
          key={i}
          src={img.url}
          alt={img.revised_prompt || `Image ${i + 1}`}
          style={{
            maxWidth: '100%',
            maxHeight: '400px',
            objectFit: 'contain',
            borderRadius: '4px'
          }}
        />
      ))}
    </div>
  )
}

export default Images
