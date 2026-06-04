'use client'

import { memo, useState } from 'react'
import { IbmWatsonAssistant } from '@carbon/icons-react'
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
  const [isReasoningExpanded, setIsReasoningExpanded] = useState(false)

  const hasToolCalls = message.tool_calls && message.tool_calls.length > 0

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
      <div className="bot-msg">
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
        <div className="ai-placeholder">
          <AgentThinkingLoader />
        </div>
      )
    } else {
      messageContent = (
        <div className="bot-msg">
          <MarkdownRenderer>{message.response_audio.transcript}</MarkdownRenderer>
          {message.response_audio.content && (
            <Audios audio={[message.response_audio]} />
          )}
        </div>
      )
    }
  } else if (!hasToolCalls) {
    // No content, no audio, no tools — genuinely still thinking.
    messageContent = (
      <div className="ai-placeholder">
        <AgentThinkingLoader />
      </div>
    )
  }
  // else: tool_calls are rendered below by <InlineToolCalls /> — they convey
  // the assistant's activity, no separate "thinking" spinner needed.

  return (
    <div className="bot-msg-section">
      <div className="bot-title-section">
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <div className="bot-title-icon">
            <IbmWatsonAssistant size={24} />
          </div>
          <span className="bot-title">Assistant</span>
        </div>
        {hasToolCalls && (
          <button
            className="reasoning-dropdown-btn"
            onClick={() => setIsReasoningExpanded(!isReasoningExpanded)}
            aria-expanded={isReasoningExpanded}
          >
            <span className="reasoning-label">View reasoning</span>
            <span className={`dropdown-icon ${isReasoningExpanded ? 'expanded' : ''}`}>▼</span>
          </button>
        )}
      </div>

      {hasToolCalls && (
        <InlineToolCalls
          toolCalls={message.tool_calls!}
          isExpanded={isReasoningExpanded}
          onToggle={() => setIsReasoningExpanded(!isReasoningExpanded)}
        />
      )}

      {messageContent}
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
    <div className="user-msg-section">
      <div className="user-title">You</div>
      <div className="user-msg">
        {message.content}
      </div>
    </div>
  )
})

AgentMessage.displayName = 'AgentMessage'
UserMessage.displayName = 'UserMessage'

export { AgentMessage, UserMessage }
