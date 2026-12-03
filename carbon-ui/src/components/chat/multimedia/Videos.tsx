import type { VideoData } from '@/types/os'
import { mediaSource } from '@/lib/inlineMedia'
import MediaLink from './MediaLink'

/** Props for the Videos multimedia component */
interface VideosProps {
  /** Array of video data objects containing URL and optional ID */
  videos: VideoData[]
}

/**
 * Videos
 *
 * Renders video attachments from an agent message using native HTML5 `<video>`
 * elements with browser controls. Displayed in a vertical stack. Only inline
 * data plays in place; an http(s) URL renders as a link (`mediaSource`).
 *
 * Returns `null` if the `videos` array is empty.
 */
const Videos = ({ videos }: VideosProps) => {
  if (!videos || videos.length === 0) return null
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
      {videos.map((video, i) => {
        const source = mediaSource(video.url)
        if (source === 'link') {
          return <MediaLink key={video.id || i} url={video.url} label={`Video ${i + 1}`} />
        }
        if (!source) return null
        return (
          <video
            key={video.id || i}
            src={video.url}
            controls
            style={{
              maxWidth: '100%',
              maxHeight: '400px',
              borderRadius: '4px'
            }}
          />
        )
      })}
    </div>
  )
}

export default Videos
