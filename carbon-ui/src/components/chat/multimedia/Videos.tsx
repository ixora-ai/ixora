import type { VideoData } from '@/types/os'

/** Props for the Videos multimedia component */
interface VideosProps {
  /** Array of video data objects containing URL and optional ID */
  videos: VideoData[]
}

/**
 * Videos
 *
 * Renders video attachments from an agent message using native HTML5 `<video>`
 * elements with browser controls. Displayed in a vertical stack.
 *
 * Returns `null` if the `videos` array is empty.
 */
const Videos = ({ videos }: VideosProps) => {
  if (!videos || videos.length === 0) return null
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
      {videos.map((video, i) => (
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
      ))}
    </div>
  )
}

export default Videos
