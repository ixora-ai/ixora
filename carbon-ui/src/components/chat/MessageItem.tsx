'use client'

import { memo, useState } from 'react'
import { Bot, UserAvatar } from '@carbon/icons-react'
import { useStore } from '@/store'
import type { ChatMessage, ToolCall } from '@/types/os'
import MarkdownRenderer from './MarkdownRenderer'
import AgentThinkingLoader from './AgentThinkingLoader'
import Images from './multimedia/Images'
import Videos from './multimedia/Videos'
import Audios from './multimedia/Audios'

/** Shared props for message sub-components */
interface MessageProps {
  /** The chat message to render */
  message: ChatMessage
}

/** Helper functions for tool call display */
const getToolEmoji = (toolName: string): string => {
  const emojiMap: { [key: string]: string } = {
    'get_latest_ibmi_info': '📚',
    'search_knowledge': '🔍',
    'query_database': '💾',
    'execute_command': '⚙️',
    'analyze_system': '🔬',
    'read_file': '📄',
    'write_to_file': '✍️',
    'list_files': '📁',
    'search_files': '🔎',
    'default': '🛠️'
  }
  return emojiMap[toolName] || emojiMap['default']
}

const getToolResultEmoji = (): string => {
  return '✅'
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

  const toggleReasoning = (event?: React.MouseEvent) => {
    if (event) {
      event.preventDefault()
      event.stopPropagation()
    }
    setIsReasoningExpanded(!isReasoningExpanded)
  }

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
  } else {
    messageContent = (
      <div className="ai-placeholder">
        <AgentThinkingLoader />
      </div>
    )
  }

  return (
    <div className="bot-msg-section">
      <div className="bot-title-section">
        <div className="bot-title-icon">
          <Bot size={32} />
        </div>
        <span className="bot-title">Assistant</span>
        {hasToolCalls && (
          <div className="reasoning-toggle">
            <button
              className="reasoning-dropdown-btn"
              onClick={toggleReasoning}
              aria-expanded={isReasoningExpanded}
            >
              <span className={`dropdown-icon ${isReasoningExpanded ? 'expanded' : ''}`}>
                ▼
              </span>
              <span className="reasoning-label">View reasoning</span>
            </button>
          </div>
        )}
      </div>

      {/* Reasoning Steps Dropdown */}
      {hasToolCalls && isReasoningExpanded && (
        <div className="reasoning-steps-container">
          <div className="reasoning-steps">
            {message.tool_calls!.map((toolCall, index) => {
              const toolCallId =
                toolCall.tool_call_id || `${toolCall.tool_name}-${toolCall.created_at}`
              const hasResult = !!(toolCall.result || toolCall.content)

              return (
                <div key={toolCallId || `${toolCall.tool_name}-${index}`}>
                  {/* Tool Call Step */}
                  <div className="reasoning-step tool-call">
                    <div className="step-header">
                      <span className="step-emoji">{getToolEmoji(toolCall.tool_name)}</span>
                      <div className="step-title">
                        Calling Tool: <span className="tool-name">{toolCall.tool_name}</span>
                      </div>
                    </div>
                    {toolCall.tool_args && Object.keys(toolCall.tool_args).length > 0 && (
                      <div className="step-content">
                        <pre className="tool-args">
                          {JSON.stringify(toolCall.tool_args, null, 2)}
                        </pre>
                      </div>
                    )}
                  </div>

                  {/* Tool Result Step */}
                  {hasResult && (
                    <div className="reasoning-step tool-result">
                      <div className="step-header">
                        <span className="step-emoji">{getToolResultEmoji()}</span>
                        <div className="step-title">
                          Tool Result: <span className="tool-name">{toolCall.tool_name}</span>
                        </div>
                      </div>
                      <div className="step-content">
                        <p className="result-preview">
                          {typeof (toolCall.result || toolCall.content) === 'string'
                            ? (toolCall.result || toolCall.content)
                            : JSON.stringify(toolCall.result || toolCall.content, null, 2)}
                        </p>
                      </div>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>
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
