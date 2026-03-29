'use client'

import { memo } from 'react'
import { Bot, UserAvatar } from '@carbon/icons-react'
import { useStore } from '@/store'
import type { ChatMessage } from '@/types/os'
import MarkdownRenderer from './MarkdownRenderer'
import AgentThinkingLoader from './AgentThinkingLoader'
import Images from './multimedia/Images'
import Videos from './multimedia/Videos'
import Audios from './multimedia/Audios'
import { InlineToolCalls } from './InlineToolCalls'

/** Shared props for message sub-components */
interface MessageProps {
  /** The chat message to render */
  message: ChatMessage
}

/**
 * AgentMessage
 *
 * Renders a single agent-side chat message. Handles four content states:
 *
 * 1. **Streaming error** — shows an error paragraph with Carbon error colour token
 * 2. **Text content** — renders via `MarkdownRenderer`, with optional `Videos`,
 *    `Images`, and `Audios` attachments below the text
 * 3. **Response audio** — shows audio player (or thinking loader while transcribing)
 * 4. **Empty / loading** — shows `AgentThinkingLoader`
 *
 * Tool calls attached to the message are rendered below the content as
 * `InlineToolCalls`, indented to align with the message body.
 *
 * Layout: horizontal flex with a `Bot` icon on the left and content on the right.
 */
const AgentMessage = ({ message }: MessageProps) => {
  const { streamingErrorMessage } = useStore()

  let messageContent
  if (message.streamingError) {
    messageContent = (
      <p style={{ color: 'var(--cds-support-error, #da1e28)' }}>
        Oops! Something went wrong while streaming.{' '}
        {streamingErrorMessage
          ? streamingErrorMessage
          : 'Please try refreshing the page or try again later.'}
      </p>
    )
  } else if (message.content) {
    messageContent = (
      <div
        style={{ display: 'flex', flexDirection: 'column', gap: '1rem', width: '100%' }}
      >
        <MarkdownRenderer>{message.content}</MarkdownRenderer>
        {message.videos && message.videos.length > 0 && (
          <Videos videos={message.videos} />
        )}
        {message.images && message.images.length > 0 && (
          <Images images={message.images} />
        )}
        {message.audio && message.audio.length > 0 && (
          <Audios audio={message.audio} />
        )}
      </div>
    )
  } else if (message.response_audio) {
    if (!message.response_audio.transcript) {
      messageContent = (
        <div style={{ marginTop: '0.5rem' }}>
          <AgentThinkingLoader />
        </div>
      )
    } else {
      messageContent = (
        <div
          style={{ display: 'flex', flexDirection: 'column', gap: '1rem', width: '100%' }}
        >
          <MarkdownRenderer>{message.response_audio.transcript}</MarkdownRenderer>
          {message.response_audio.content && (
            <Audios audio={[message.response_audio]} />
          )}
        </div>
      )
    }
  } else {
    messageContent = (
      <div style={{ marginTop: '0.5rem' }}>
        <AgentThinkingLoader />
      </div>
    )
  }

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: '0.5rem'
      }}
    >
      <div
        style={{
          display: 'flex',
          flexDirection: 'row',
          alignItems: 'flex-start',
          gap: '1rem'
        }}
      >
        <div style={{ flexShrink: 0, paddingTop: '2px' }}>
          <Bot size={20} />
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          {messageContent}
        </div>
      </div>
      {message.tool_calls && message.tool_calls.length > 0 && (
        <div style={{ paddingLeft: '2.25rem' }}>
          <InlineToolCalls toolCalls={message.tool_calls} />
        </div>
      )}
    </div>
  )
}

/**
 * UserMessage
 *
 * Renders a single user-side chat message. Memoized to avoid re-renders when
 * only agent messages are appended.
 *
 * Layout: horizontal flex with a `UserAvatar` icon on the left and the raw
 * message text (non-markdown) on the right, styled with `cds-text-secondary`.
 */
const UserMessage = memo(({ message }: MessageProps) => {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'row',
        alignItems: 'flex-start',
        gap: '1rem',
        paddingTop: '1rem'
      }}
    >
      <div style={{ flexShrink: 0, paddingTop: '2px' }}>
        <UserAvatar size={20} />
      </div>
      <div
        style={{
          fontSize: '0.875rem',
          color: 'var(--cds-text-secondary, #525252)',
          wordBreak: 'break-word'
        }}
      >
        {message.content}
      </div>
    </div>
  )
})

AgentMessage.displayName = 'AgentMessage'
UserMessage.displayName = 'UserMessage'

export { AgentMessage, UserMessage }
