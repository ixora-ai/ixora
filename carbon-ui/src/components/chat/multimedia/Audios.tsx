import type { AudioData, ResponseAudio } from '@/types/os'
import { mediaSource } from '@/lib/inlineMedia'
import MediaLink from './MediaLink'

/** Props for the Audios multimedia component */
interface AudiosProps {
  /**
   * Array of audio items. Accepts both `AudioData` (url-based) and
   * `ResponseAudio` (base64 content from response_audio field).
   */
  audio: AudioData[] | ResponseAudio[]
}

/**
 * Audios
 *
 * Renders audio attachments from an agent message using native HTML5 `<audio>`
 * elements with browser controls. Supports two source formats:
 *
 * - `AudioData` — uses `item.url` directly
 * - `ResponseAudio` — constructs a base64 data URI from `base64_audio` + `mime_type`
 *
 * Only inline data plays in place; an http(s) URL renders as a link
 * (`mediaSource`). Items where no valid source can be determined are
 * silently skipped.
 * Returns `null` if all items are empty or the array itself is empty.
 */
const Audios = ({ audio }: AudiosProps) => {
  if (!audio || audio.length === 0) return null
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
      {audio.map((item, i) => {
        const src =
          'url' in item && item.url
            ? item.url
            : 'base64_audio' in item && item.base64_audio && 'mime_type' in item
              ? `data:${item.mime_type};base64,${item.base64_audio}`
              : undefined
        if (!src) return null
        const source = mediaSource(src)
        if (source === 'link') return <MediaLink key={i} url={src} label={`Audio ${i + 1}`} />
        if (!source) return null
        return (
          <audio
            key={i}
            src={src}
            controls
            style={{ width: '100%', maxWidth: '400px' }}
          />
        )
      })}
    </div>
  )
}

export default Audios
