'use client'

import { InlineLoading } from '@carbon/react'

/**
 * AgentThinkingLoader
 *
 * Animated loading indicator shown while an agent is processing a request and
 * no response content has arrived yet. Uses Carbon `InlineLoading` with
 * `status="active"` so the spinner animates continuously.
 *
 * Rendered by `AgentMessage` when `message.content` is empty and no error
 * has occurred (i.e., the SSE stream is active but hasn't emitted text yet).
 */
const AgentThinkingLoader = () => (
  <InlineLoading description="Thinking…" status="active" />
)

export default AgentThinkingLoader
