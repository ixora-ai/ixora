import { useCallback } from 'react'

import { APIRoutes } from '@/api/routes'
import { cancelAgentRunAPI, cancelTeamRunAPI } from '@/api/os'

import useChatActions from '@/hooks/useChatActions'
import { useStore } from '../store'
import { RunEvent, RunResponseContent, type RunResponse } from '@/types/os'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'
import useAIResponseStream from './useAIResponseStream'
import { ToolCall } from '@/types/os'
import { useQueryState } from 'nuqs'
import { getJsonMarkdown } from '@/lib/utils'

const useAIChatStreamHandler = () => {
  const setMessages = useStore((state) => state.setMessages)
  const { addMessage, focusChatInput } = useChatActions()
  const [agentId] = useQueryState('agent')
  const [teamId] = useQueryState('team')
  const [sessionId, setSessionId] = useQueryState('session')
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const mode = useStore((state) => state.mode)
  const setStreamingErrorMessage = useStore(
    (state) => state.setStreamingErrorMessage
  )
  const setIsStreaming = useStore((state) => state.setIsStreaming)
  const setSessionsData = useStore((state) => state.setSessionsData)
  const { streamResponse } = useAIResponseStream()

  // Streaming tool call state
  const setStreamingToolCalls = useStore((state) => state.setStreamingToolCalls)
  const setInProgressToolCallIds = useStore(
    (state) => state.setInProgressToolCallIds
  )
  const setIsPaused = useStore((state) => state.setIsPaused)
  const setPausedRequirements = useStore(
    (state) => state.setPausedRequirements
  )

  const updateMessagesWithErrorState = useCallback(() => {
    setMessages((prevMessages) => {
      const newMessages = [...prevMessages]
      const lastMessage = newMessages[newMessages.length - 1]
      if (lastMessage && lastMessage.role === 'agent') {
        lastMessage.streamingError = true
      }
      return newMessages
    })
  }, [setMessages])

  /**
   * Processes a new tool call and adds it to the message
   * @param toolCall - The tool call to add
   * @param prevToolCalls - The previous tool calls array
   * @returns Updated tool calls array
   */
  const processToolCall = useCallback(
    (toolCall: ToolCall, prevToolCalls: ToolCall[] = []) => {
      const toolCallId =
        toolCall.tool_call_id || `${toolCall.tool_name}-${toolCall.created_at}`

      const existingToolCallIndex = prevToolCalls.findIndex(
        (tc) =>
          (tc.tool_call_id && tc.tool_call_id === toolCall.tool_call_id) ||
          (!tc.tool_call_id &&
            toolCall.tool_name &&
            toolCall.created_at &&
            `${tc.tool_name}-${tc.created_at}` === toolCallId)
      )
      if (existingToolCallIndex >= 0) {
        const updatedToolCalls = [...prevToolCalls]
        updatedToolCalls[existingToolCallIndex] = {
          ...updatedToolCalls[existingToolCallIndex],
          ...toolCall
        }
        return updatedToolCalls
      } else {
        return [...prevToolCalls, toolCall]
      }
    },
    []
  )

  /**
   * Processes tool calls from a chunk, handling both single tool object and tools array formats
   * @param chunk - The chunk containing tool call data
   * @param existingToolCalls - The existing tool calls array
   * @returns Updated tool calls array
   */
  const processChunkToolCalls = useCallback(
    (
      chunk: RunResponseContent | RunResponse,
      existingToolCalls: ToolCall[] = []
    ) => {
      let updatedToolCalls = [...existingToolCalls]
      // Handle new single tool object format
      if (chunk.tool) {
        updatedToolCalls = processToolCall(chunk.tool, updatedToolCalls)
      }
      // Handle legacy tools array format
      if (chunk.tools && chunk.tools.length > 0) {
        for (const toolCall of chunk.tools) {
          updatedToolCalls = processToolCall(toolCall, updatedToolCalls)
        }
      }

      return updatedToolCalls
    },
    [processToolCall]
  )

  const handleStreamResponse = useCallback(
    async (input: string | FormData) => {
      setIsStreaming(true)
      setIsPaused(false)
      // Clear streaming tool call state at start
      setStreamingToolCalls([])
      setInProgressToolCallIds(new Set<string>())

      // Create AbortController for this run
      const controller = new AbortController()
      useStore.getState().setAbortController(controller)

      const formData = input instanceof FormData ? input : new FormData()
      if (typeof input === 'string') {
        formData.append('message', input)
      }

      setMessages((prevMessages) => {
        if (prevMessages.length >= 2) {
          const lastMessage = prevMessages[prevMessages.length - 1]
          const secondLastMessage = prevMessages[prevMessages.length - 2]
          if (
            lastMessage.role === 'agent' &&
            lastMessage.streamingError &&
            secondLastMessage.role === 'user'
          ) {
            return prevMessages.slice(0, -2)
          }
        }
        return prevMessages
      })

      addMessage({
        role: 'user',
        content: formData.get('message') as string,
        created_at: Math.floor(Date.now() / 1000)
      })

      addMessage({
        role: 'agent',
        content: '',
        tool_calls: [],
        streamingError: false,
        created_at: Math.floor(Date.now() / 1000) + 1
      })

      let lastContent = ''
      let newSessionId = sessionId
      try {
        const endpointUrl = constructEndpointUrl(selectedEndpoint)

        let RunUrl: string | null = null

        if (mode === 'team' && teamId) {
          RunUrl = APIRoutes.TeamRun(endpointUrl, teamId)
        } else if (mode === 'agent' && agentId) {
          RunUrl = APIRoutes.AgentRun(endpointUrl).replace(
            '{agent_id}',
            agentId
          )
        }

        if (!RunUrl) {
          updateMessagesWithErrorState()
          setStreamingErrorMessage('Please select an agent or team first.')
          setIsStreaming(false)
          return
        }

        formData.append('stream', 'true')
        formData.append('session_id', sessionId ?? '')

        // Create headers with auth token if available
        const headers: Record<string, string> = {}
        if (authToken) {
          headers['Authorization'] = `Bearer ${authToken}`
        }

        await streamResponse({
          apiUrl: RunUrl,
          headers,
          requestBody: formData,
          signal: controller.signal,
          onChunk: (chunk: RunResponse) => {
            if (
              chunk.event === RunEvent.RunStarted ||
              chunk.event === RunEvent.TeamRunStarted ||
              chunk.event === RunEvent.ReasoningStarted ||
              chunk.event === RunEvent.TeamReasoningStarted
            ) {
              newSessionId = chunk.session_id as string
              setSessionId(chunk.session_id as string)
              // Track run ID for cancellation
              if (chunk.run_id) {
                useStore.getState().setCurrentRunId(chunk.run_id)
              }
              if (
                (!sessionId || sessionId !== chunk.session_id) &&
                chunk.session_id
              ) {
                const sessionData = {
                  session_id: chunk.session_id as string,
                  session_name: formData.get('message') as string,
                  created_at: chunk.created_at
                }
                setSessionsData((prevSessionsData) => {
                  const sessionExists = prevSessionsData?.some(
                    (session) => session.session_id === chunk.session_id
                  )
                  if (sessionExists) {
                    return prevSessionsData
                  }
                  return [sessionData, ...(prevSessionsData ?? [])]
                })
              }
            } else if (
              chunk.event === RunEvent.ToolCallStarted ||
              chunk.event === RunEvent.TeamToolCallStarted ||
              chunk.event === RunEvent.ToolCallCompleted ||
              chunk.event === RunEvent.TeamToolCallCompleted
            ) {
              const isStarted =
                chunk.event === RunEvent.ToolCallStarted ||
                chunk.event === RunEvent.TeamToolCallStarted
              const toolCallId =
                chunk.tool?.tool_call_id ||
                `${chunk.tool?.tool_name}-${chunk.tool?.created_at}`

              // Track in-progress tool calls
              setInProgressToolCallIds((prevIds: Set<string>) => {
                const newIds = new Set(prevIds)
                if (isStarted && toolCallId) {
                  newIds.add(toolCallId)
                } else if (toolCallId) {
                  newIds.delete(toolCallId)
                }
                return newIds
              })

              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (lastMessage && lastMessage.role === 'agent') {
                  lastMessage.tool_calls = processChunkToolCalls(
                    chunk,
                    lastMessage.tool_calls
                  )
                  // Always sync to streaming tool calls store for live updates
                  setStreamingToolCalls([...(lastMessage.tool_calls || [])])
                }
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.RunContent ||
              chunk.event === RunEvent.TeamRunContent
            ) {
              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (
                  lastMessage &&
                  lastMessage.role === 'agent' &&
                  typeof chunk.content === 'string'
                ) {
                  const uniqueContent = chunk.content.replace(lastContent, '')
                  lastMessage.content += uniqueContent
                  lastContent = chunk.content

                  // Handle tool calls streaming
                  lastMessage.tool_calls = processChunkToolCalls(
                    chunk,
                    lastMessage.tool_calls
                  )
                  if (chunk.extra_data?.reasoning_steps) {
                    lastMessage.extra_data = {
                      ...lastMessage.extra_data,
                      reasoning_steps: chunk.extra_data.reasoning_steps
                    }
                  }

                  if (chunk.extra_data?.references) {
                    lastMessage.extra_data = {
                      ...lastMessage.extra_data,
                      references: chunk.extra_data.references
                    }
                  }

                  lastMessage.created_at =
                    chunk.created_at ?? lastMessage.created_at
                  if (chunk.images) {
                    lastMessage.images = chunk.images
                  }
                  if (chunk.videos) {
                    lastMessage.videos = chunk.videos
                  }
                  if (chunk.audio) {
                    lastMessage.audio = chunk.audio
                  }
                } else if (
                  lastMessage &&
                  lastMessage.role === 'agent' &&
                  typeof chunk?.content !== 'string' &&
                  chunk.content !== null
                ) {
                  const jsonBlock = getJsonMarkdown(chunk?.content)

                  lastMessage.content += jsonBlock
                  lastContent = jsonBlock
                } else if (
                  chunk.response_audio?.transcript &&
                  typeof chunk.response_audio?.transcript === 'string'
                ) {
                  const transcript = chunk.response_audio.transcript
                  lastMessage.response_audio = {
                    ...lastMessage.response_audio,
                    transcript:
                      lastMessage.response_audio?.transcript + transcript
                  }
                }
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.ReasoningStep ||
              chunk.event === RunEvent.TeamReasoningStep
            ) {
              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (lastMessage && lastMessage.role === 'agent') {
                  const existingSteps =
                    lastMessage.extra_data?.reasoning_steps ?? []
                  const incomingSteps = chunk.extra_data?.reasoning_steps ?? []
                  lastMessage.extra_data = {
                    ...lastMessage.extra_data,
                    reasoning_steps: [...existingSteps, ...incomingSteps]
                  }
                }
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.ReasoningCompleted ||
              chunk.event === RunEvent.TeamReasoningCompleted
            ) {
              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (lastMessage && lastMessage.role === 'agent') {
                  if (chunk.extra_data?.reasoning_steps) {
                    lastMessage.extra_data = {
                      ...lastMessage.extra_data,
                      reasoning_steps: chunk.extra_data.reasoning_steps
                    }
                  }
                }
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.RunPaused ||
              chunk.event === RunEvent.TeamRunPaused
            ) {
              // Run paused — tool(s) need user confirmation before execution
              setIsPaused(true)
              setPausedRequirements(chunk.requirements ?? [])

              // Update tool calls with confirmation data from the paused tools
              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (lastMessage && lastMessage.role === 'agent') {
                  lastMessage.tool_calls = processChunkToolCalls(
                    chunk,
                    lastMessage.tool_calls
                  )
                  setStreamingToolCalls([...(lastMessage.tool_calls || [])])
                }
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.RunContinued ||
              chunk.event === RunEvent.TeamRunContinued
            ) {
              // Run resumed after approval — clear pause state
              setIsPaused(false)
            } else if (
              chunk.event === RunEvent.RunError ||
              chunk.event === RunEvent.TeamRunError ||
              chunk.event === RunEvent.TeamRunCancelled
            ) {
              updateMessagesWithErrorState()
              const errorContent =
                (chunk.content as string) ||
                (chunk.event === RunEvent.TeamRunCancelled
                  ? 'Run cancelled'
                  : 'Error during run')
              setStreamingErrorMessage(errorContent)
              if (newSessionId) {
                setSessionsData(
                  (prevSessionsData) =>
                    prevSessionsData?.filter(
                      (session) => session.session_id !== newSessionId
                    ) ?? null
                )
              }
            } else if (
              chunk.event === RunEvent.UpdatingMemory ||
              chunk.event === RunEvent.TeamMemoryUpdateStarted ||
              chunk.event === RunEvent.TeamMemoryUpdateCompleted
            ) {
              // No-op for now; could surface a lightweight UI indicator in the future
            } else if (
              chunk.event === RunEvent.RunCompleted ||
              chunk.event === RunEvent.TeamRunCompleted
            ) {
              setMessages((prevMessages) => {
                const newMessages = prevMessages.map((message, index) => {
                  if (
                    index === prevMessages.length - 1 &&
                    message.role === 'agent'
                  ) {
                    let updatedContent: string
                    if (typeof chunk.content === 'string') {
                      updatedContent = chunk.content
                    } else {
                      try {
                        updatedContent = JSON.stringify(chunk.content)
                      } catch {
                        updatedContent = 'Error parsing response'
                      }
                    }
                    return {
                      ...message,
                      content: updatedContent,
                      tool_calls: processChunkToolCalls(
                        chunk,
                        message.tool_calls
                      ),
                      images: chunk.images ?? message.images,
                      videos: chunk.videos ?? message.videos,
                      response_audio: chunk.response_audio,
                      created_at: chunk.created_at ?? message.created_at,
                      extra_data: {
                        reasoning_steps:
                          chunk.extra_data?.reasoning_steps ??
                          message.extra_data?.reasoning_steps,
                        references:
                          chunk.extra_data?.references ??
                          message.extra_data?.references
                      }
                    }
                  }
                  return message
                })
                return newMessages
              })
            }
          },
          onError: (error) => {
            updateMessagesWithErrorState()
            setStreamingErrorMessage(error.message)
            if (newSessionId) {
              setSessionsData(
                (prevSessionsData) =>
                  prevSessionsData?.filter(
                    (session) => session.session_id !== newSessionId
                  ) ?? null
              )
            }
          },
          onComplete: () => {}
        })
      } catch (error) {
        updateMessagesWithErrorState()
        setStreamingErrorMessage(
          error instanceof Error ? error.message : String(error)
        )
        if (newSessionId) {
          setSessionsData(
            (prevSessionsData) =>
              prevSessionsData?.filter(
                (session) => session.session_id !== newSessionId
              ) ?? null
          )
        }
      } finally {
        focusChatInput()
        // If run is paused (awaiting tool confirmation), keep streaming/pause state
        // so the UI shows approve/reject buttons. Only clean up on actual completion.
        const { isPaused } = useStore.getState()
        if (!isPaused) {
          setIsStreaming(false)
          useStore.getState().setCurrentRunId(null)
          useStore.getState().setAbortController(null)
        }
      }
    },
    [
      setMessages,
      addMessage,
      updateMessagesWithErrorState,
      selectedEndpoint,
      authToken,
      streamResponse,
      agentId,
      teamId,
      mode,
      setStreamingErrorMessage,
      setIsStreaming,
      focusChatInput,
      setSessionsData,
      sessionId,
      setSessionId,
      processChunkToolCalls,
      setStreamingToolCalls,
      setInProgressToolCallIds,
      setIsPaused,
      setPausedRequirements
    ]
  )

  /**
   * Continue a paused run after tool confirmation.
   * Sends approved/rejected tools to the backend and resumes streaming.
   */
  const continueRun = useCallback(
    async (approvedTools: ToolCall[]) => {
      const { currentRunId, mode, pausedRequirements } = useStore.getState()
      if (!currentRunId) return

      const endpointUrl = constructEndpointUrl(selectedEndpoint)
      let continueUrl: string | null = null

      if (mode === 'agent' && agentId) {
        continueUrl = APIRoutes.ContinueAgentRun(
          endpointUrl,
          agentId,
          currentRunId
        )
      } else if (mode === 'team' && teamId) {
        continueUrl = APIRoutes.ContinueTeamRun(
          endpointUrl,
          teamId,
          currentRunId
        )
      }

      if (!continueUrl) return

      setIsPaused(false)

      // Build tool executions for the continue request
      const toolExecutions = approvedTools.map((tc) => ({
        tool_call_id: tc.tool_call_id,
        tool_name: tc.tool_name,
        tool_args: tc.tool_args,
        result: tc.result,
        confirmed: tc.confirmed,
        confirmation_note: tc.confirmation_note,
        requires_confirmation: tc.requires_confirmation,
        approval_id: tc.approval_id,
        external_execution_required: tc.external_execution_required,
      }))

      const formData = new FormData()
      formData.append('session_id', sessionId ?? '')
      formData.append('stream', 'true')
      if (mode === 'team') {
        // The team continue route reads approvals from `requirements` (a list
        // of RunRequirement dicts) and silently drops `tools`, which only the
        // agent route reads. Its binder matches every entry to a stored
        // requirement (by id, then unique tool_call_id) and refuses the whole
        // payload if any entry matches none — so resend the paused run's
        // requirements exactly as issued with the decision stamped, never the
        // run's tool list, which also holds the completed non-gated calls.
        const decisions = new Map<string, boolean>()
        for (const tc of approvedTools) {
          if (tc.confirmed != null) decisions.set(tc.tool_call_id, tc.confirmed)
        }
        const requirements = pausedRequirements.map((req) => {
          const decision = req.tool_execution
            ? decisions.get(req.tool_execution.tool_call_id)
            : undefined
          return decision == null
            ? req
            : {
                ...req,
                tool_execution: { ...req.tool_execution, confirmed: decision }
              }
        })
        formData.append('requirements', JSON.stringify(requirements))
      } else {
        formData.append('tools', JSON.stringify(toolExecutions))
      }

      const headers: Record<string, string> = {}
      if (authToken) {
        headers['Authorization'] = `Bearer ${authToken}`
      }

      // Track the last cumulative chunk content so we can extract only the delta
      let lastContinueContent = ''

      // Create new AbortController for the continued stream
      const controller = new AbortController()
      useStore.getState().setAbortController(controller)

      try {
        await streamResponse({
          apiUrl: continueUrl,
          headers,
          requestBody: formData,
          signal: controller.signal,
          onChunk: (chunk: RunResponse) => {
            if (
              chunk.event === RunEvent.RunContinued ||
              chunk.event === RunEvent.TeamRunContinued
            ) {
              setIsPaused(false)
            } else if (
              chunk.event === RunEvent.ToolCallStarted ||
              chunk.event === RunEvent.ToolCallCompleted ||
              chunk.event === RunEvent.TeamToolCallStarted ||
              chunk.event === RunEvent.TeamToolCallCompleted
            ) {
              const isStarted =
                chunk.event === RunEvent.ToolCallStarted ||
                chunk.event === RunEvent.TeamToolCallStarted
              const toolCallId =
                chunk.tool?.tool_call_id ||
                `${chunk.tool?.tool_name}-${chunk.tool?.created_at}`

              setInProgressToolCallIds((prevIds: Set<string>) => {
                const newIds = new Set(prevIds)
                if (isStarted && toolCallId) newIds.add(toolCallId)
                else if (toolCallId) newIds.delete(toolCallId)
                return newIds
              })

              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (lastMessage && lastMessage.role === 'agent') {
                  lastMessage.tool_calls = processChunkToolCalls(
                    chunk,
                    lastMessage.tool_calls
                  )
                  setStreamingToolCalls([...(lastMessage.tool_calls || [])])
                }
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.RunContent ||
              chunk.event === RunEvent.TeamRunContent
            ) {
              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (
                  lastMessage &&
                  lastMessage.role === 'agent' &&
                  typeof chunk.content === 'string'
                ) {
                  // Chunks are cumulative — extract only the new delta and append
                  const uniqueContent = chunk.content.replace(lastContinueContent, '')
                  lastMessage.content += uniqueContent
                  lastContinueContent = chunk.content
                  lastMessage.tool_calls = processChunkToolCalls(
                    chunk,
                    lastMessage.tool_calls
                  )
                  lastMessage.created_at =
                    chunk.created_at ?? lastMessage.created_at
                }
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.RunPaused ||
              chunk.event === RunEvent.TeamRunPaused
            ) {
              // Paused again (another confirmation needed)
              setIsPaused(true)
              setPausedRequirements(chunk.requirements ?? [])
              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (lastMessage && lastMessage.role === 'agent') {
                  lastMessage.tool_calls = processChunkToolCalls(
                    chunk,
                    lastMessage.tool_calls
                  )
                  setStreamingToolCalls([...(lastMessage.tool_calls || [])])
                }
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.RunCompleted ||
              chunk.event === RunEvent.TeamRunCompleted
            ) {
              setMessages((prevMessages) => {
                const newMessages = prevMessages.map((message, index) => {
                  if (
                    index === prevMessages.length - 1 &&
                    message.role === 'agent'
                  ) {
                    return {
                      ...message,
                      content:
                        typeof chunk.content === 'string'
                          ? chunk.content
                          : JSON.stringify(chunk.content),
                      tool_calls: processChunkToolCalls(
                        chunk,
                        message.tool_calls
                      ),
                      created_at: chunk.created_at ?? message.created_at,
                      extra_data: {
                        reasoning_steps:
                          chunk.extra_data?.reasoning_steps ??
                          message.extra_data?.reasoning_steps,
                        references:
                          chunk.extra_data?.references ??
                          message.extra_data?.references
                      }
                    }
                  }
                  return message
                })
                return newMessages
              })
            } else if (
              chunk.event === RunEvent.RunError ||
              chunk.event === RunEvent.TeamRunError ||
              chunk.event === RunEvent.TeamRunCancelled
            ) {
              setMessages((prevMessages) => {
                const newMessages = [...prevMessages]
                const lastMessage = newMessages[newMessages.length - 1]
                if (lastMessage && lastMessage.role === 'agent') {
                  lastMessage.streamingError = true
                }
                return newMessages
              })
              setStreamingErrorMessage(
                typeof chunk.content === 'string'
                  ? chunk.content
                  : chunk.event === RunEvent.TeamRunCancelled
                    ? 'Run cancelled'
                    : 'Error during run'
              )
            }
          },
          onError: (error) => {
            setIsPaused(true)
            setStreamingErrorMessage(error?.message || 'Failed to continue run')
          },
          onComplete: () => {}
        })
      } finally {
        const stillPaused = useStore.getState().isPaused
        if (!stillPaused) {
          setIsStreaming(false)
          useStore.getState().setCurrentRunId(null)
        }
        useStore.getState().setAbortController(null)
        focusChatInput()
      }
    },
    [
      selectedEndpoint,
      authToken,
      agentId,
      teamId,
      sessionId,
      mode,
      streamResponse,
      setMessages,
      setIsStreaming,
      setIsPaused,
      processChunkToolCalls,
      setStreamingToolCalls,
      setInProgressToolCallIds,
      setPausedRequirements,
      setStreamingErrorMessage,
      focusChatInput
    ]
  )

  const cancelRun = useCallback(async () => {
    const { abortController, currentRunId, mode } = useStore.getState()
    const [agentIdValue] = [agentId]
    const [teamIdValue] = [teamId]

    // 1. Abort the client-side stream
    if (abortController) {
      abortController.abort()
    }

    // 2. Notify backend to cancel server-side processing
    if (currentRunId) {
      try {
        if (mode === 'agent' && agentIdValue) {
          await cancelAgentRunAPI(
            constructEndpointUrl(selectedEndpoint),
            agentIdValue,
            currentRunId,
            sessionId,
            authToken
          )
        } else if (mode === 'team' && teamIdValue) {
          await cancelTeamRunAPI(
            constructEndpointUrl(selectedEndpoint),
            teamIdValue,
            currentRunId,
            sessionId,
            authToken
          )
        }
      } catch {
        // Backend cancel is best-effort — stream is already aborted client-side
      }
    }

    // 3. Clean up UI state
    setIsStreaming(false)
    setStreamingErrorMessage('')
    useStore.getState().setCurrentRunId(null)
    useStore.getState().setAbortController(null)

    // 4. Mark the last agent message as cancelled (add a cancelled indicator)
    setMessages((prevMessages) => {
      const newMessages = [...prevMessages]
      const lastMessage = newMessages[newMessages.length - 1]
      if (lastMessage && lastMessage.role === 'agent') {
        if (!lastMessage.content || lastMessage.content.trim() === '') {
          lastMessage.content = '(Run cancelled)'
        }
        lastMessage.streamingError = false // Not an error — intentional cancel
      }
      return newMessages
    })

    focusChatInput()
  }, [
    agentId,
    teamId,
    sessionId,
    selectedEndpoint,
    authToken,
    setIsStreaming,
    setStreamingErrorMessage,
    setMessages,
    focusChatInput
  ])

  return { handleStreamResponse, cancelRun, continueRun }
}

export default useAIChatStreamHandler
