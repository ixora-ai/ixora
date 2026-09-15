export interface ToolCall {
  role: 'user' | 'tool' | 'system' | 'assistant'
  content: string | null
  result?: string | null
  tool_call_id: string
  tool_name: string
  tool_args: Record<string, string>
  tool_call_error: boolean
  metrics?: {
    time?: number
    duration?: number
  }
  created_at: number
  // HITL confirmation fields (from ToolExecution)
  requires_confirmation?: boolean
  confirmed?: boolean
  confirmation_note?: string
  approval_id?: string
  external_execution_required?: boolean
}

/**
 * A HITL requirement of a paused run, as issued on RunPaused / TeamRunPaused
 * (agno `RunRequirement.to_dict()`). Resent as issued on continue — `id` and
 * `tool_execution.tool_call_id` are what the server binds the decision by.
 */
export interface RunRequirement {
  id: string
  tool_execution?: ToolCall
  confirmation?: boolean | null
  [key: string]: unknown
}

export interface ReasoningSteps {
  title: string
  action?: string
  result: string
  reasoning: string
  confidence?: number
  next_action?: string
}
export interface ReasoningStepProps {
  index: number
  stepTitle: string
}
export interface ReasoningProps {
  reasoning: ReasoningSteps[]
}

export type ToolCallProps = {
  tools: ToolCall
}
interface ModelMessage {
  content: string | null
  context?: MessageContext[]
  created_at: number
  metrics?: {
    time: number
    prompt_tokens: number
    input_tokens: number
    completion_tokens: number
    output_tokens: number
  }
  name: string | null
  role: string
  tool_args?: unknown
  tool_call_id: string | null
  tool_calls: Array<{
    function: {
      arguments: string
      name: string
    }
    id: string
    type: string
  }> | null
}

export interface Model {
  name: string
  model: string
  provider: string
}

export interface Agent {
  agent_id: string
  name: string
  description: string
  model: Model
  storage?: boolean
}

export interface Team {
  team_id: string
  name: string
  description: string
  model: Model
  storage?: boolean
}

interface MessageContext {
  query: string
  docs?: Array<Record<string, object>>
  time?: number
}

export enum RunEvent {
  RunStarted = 'RunStarted',
  RunContent = 'RunContent',
  RunCompleted = 'RunCompleted',
  RunError = 'RunError',
  RunOutput = 'RunOutput',
  UpdatingMemory = 'UpdatingMemory',
  ToolCallStarted = 'ToolCallStarted',
  ToolCallCompleted = 'ToolCallCompleted',
  MemoryUpdateStarted = 'MemoryUpdateStarted',
  MemoryUpdateCompleted = 'MemoryUpdateCompleted',
  ReasoningStarted = 'ReasoningStarted',
  ReasoningStep = 'ReasoningStep',
  ReasoningCompleted = 'ReasoningCompleted',
  RunCancelled = 'RunCancelled',
  RunPaused = 'RunPaused',
  RunContinued = 'RunContinued',
  // Team Events
  TeamRunStarted = 'TeamRunStarted',
  TeamRunPaused = 'TeamRunPaused',
  TeamRunContinued = 'TeamRunContinued',
  TeamRunContent = 'TeamRunContent',
  TeamRunCompleted = 'TeamRunCompleted',
  TeamRunError = 'TeamRunError',
  TeamRunCancelled = 'TeamRunCancelled',
  TeamToolCallStarted = 'TeamToolCallStarted',
  TeamToolCallCompleted = 'TeamToolCallCompleted',
  TeamReasoningStarted = 'TeamReasoningStarted',
  TeamReasoningStep = 'TeamReasoningStep',
  TeamReasoningCompleted = 'TeamReasoningCompleted',
  TeamMemoryUpdateStarted = 'TeamMemoryUpdateStarted',
  TeamMemoryUpdateCompleted = 'TeamMemoryUpdateCompleted'
}

export interface ResponseAudio {
  id?: string
  content?: string
  transcript?: string
  channels?: number
  sample_rate?: number
}

export interface NewRunResponse {
  status: 'RUNNING' | 'PAUSED' | 'CANCELLED'
}

export interface RunResponseContent {
  content?: string | object
  content_type: string
  context?: MessageContext[]
  event: RunEvent
  event_data?: object
  messages?: ModelMessage[]
  metrics?: object
  model?: string
  run_id?: string
  agent_id?: string
  session_id?: string
  tool?: ToolCall
  tools?: Array<ToolCall>
  requirements?: RunRequirement[]
  created_at: number
  extra_data?: AgentExtraData
  images?: ImageData[]
  videos?: VideoData[]
  audio?: AudioData[]
  response_audio?: ResponseAudio
}

export interface RunResponse {
  content?: string | object
  content_type: string
  context?: MessageContext[]
  event: RunEvent
  event_data?: object
  messages?: ModelMessage[]
  metrics?: object
  model?: string
  run_id?: string
  agent_id?: string
  session_id?: string
  tool?: ToolCall
  tools?: Array<ToolCall>
  requirements?: RunRequirement[]
  created_at: number
  extra_data?: AgentExtraData
  images?: ImageData[]
  videos?: VideoData[]
  audio?: AudioData[]
  response_audio?: ResponseAudio
}

export interface AgentExtraData {
  reasoning_steps?: ReasoningSteps[]
  reasoning_messages?: ReasoningMessage[]
  references?: ReferenceData[]
}

export interface AgentExtraData {
  reasoning_messages?: ReasoningMessage[]
  references?: ReferenceData[]
}

export interface ReasoningMessage {
  role: 'user' | 'tool' | 'system' | 'assistant'
  content: string | null
  tool_call_id?: string
  tool_name?: string
  tool_args?: Record<string, string>
  tool_call_error?: boolean
  metrics?: {
    time: number
  }
  created_at?: number
}
export interface ChatMessage {
  role: 'user' | 'agent' | 'system' | 'tool'
  content: string
  streamingError?: boolean
  created_at: number
  tool_calls?: ToolCall[]
  extra_data?: {
    reasoning_steps?: ReasoningSteps[]
    reasoning_messages?: ReasoningMessage[]
    references?: ReferenceData[]
  }
  images?: ImageData[]
  videos?: VideoData[]
  audio?: AudioData[]
  response_audio?: ResponseAudio
}

export interface AgentDetails {
  id: string
  name?: string
  description?: string
  db_id?: string
  // Model
  model?: Model
}

export interface TeamDetails {
  id: string
  name?: string
  description?: string
  db_id?: string

  // Model
  model?: Model
}

export interface ImageData {
  revised_prompt: string
  url: string
}

export interface VideoData {
  id: number
  eta: number
  url: string
}

export interface AudioData {
  base64_audio?: string
  mime_type?: string
  url?: string
  id?: string
  content?: string
  channels?: number
  sample_rate?: number
}

export interface ReferenceData {
  query: string
  references: Reference[]
  time?: number
}

export interface Reference {
  content: string
  meta_data: {
    chunk: number
    chunk_size: number
  }
  name: string
}

export type SessionType = 'agent' | 'team' | 'workflow'

export interface SessionEntry {
  session_id: string
  session_name: string
  created_at: number
  updated_at?: number
  // Enriched at fetch time from agent/team context
  agent_id?: string
  team_id?: string
}

export interface Pagination {
  page: number
  limit: number
  total_pages: number
  total_count: number
}

export interface Sessions extends SessionEntry {
  data: SessionEntry[]
  meta: Pagination
}

// Session detail from GET /sessions/{session_id}/runs response
export interface RunDetail {
  run_id: string
  run_input: string
  content: string | object
  content_type?: string
  event?: string
  tools?: ToolCall[]
  extra_data?: {
    reasoning_steps?: ReasoningSteps[]
    reasoning_messages?: ReasoningMessage[]
    references?: ReferenceData[]
  }
  images?: ImageData[]
  videos?: VideoData[]
  audio?: AudioData[]
  response_audio?: ResponseAudio
  metrics?: RunMetrics
  created_at: number
}

export interface RunMetrics {
  input_tokens?: number
  output_tokens?: number
  total_tokens?: number
  time_to_first_token?: number
  duration?: number
}

export interface SessionDetail {
  session_id: string
  session_name?: string
  agent_id?: string
  team_id?: string
  model?: Model
  model_id?: string
  model_provider?: string
  created_at: number
  updated_at?: number
  runs: RunDetail[]
  metrics?: RunMetrics
}

export interface PaginationInfo {
  page: number
  limit: number
  total_pages: number
  total_count: number
}

export interface PaginatedResponse<T> {
  data: T[]
  meta: PaginationInfo
}

// Agent full config from GET /agents/{agent_id}
export interface AgentToolDefinition {
  name: string
  description?: string
  parameters?: Record<string, unknown>
}

export interface AgentToolsConfig {
  tools: AgentToolDefinition[]
}

export interface AgentSessionsConfig {
  session_table?: string
  add_history_to_context?: boolean
  num_history_runs?: number
}

export interface AgentKnowledgeConfig {
  db_id?: string
  knowledge_table?: string
}

export interface AgentMemoryConfig {
  enable_agentic_memory?: boolean
  update_memory_on_run?: boolean
  model?: Model
}

export interface AgentDefaultToolsConfig {
  [key: string]: boolean
}

export interface AgentSystemMessageConfig {
  instructions?: string
  markdown?: boolean
  add_datetime_to_context?: boolean
}

export interface AgentFullConfig {
  id: string
  name?: string
  description?: string
  db_id?: string
  model?: Model
  tools?: AgentToolsConfig
  sessions?: AgentSessionsConfig
  knowledge?: AgentKnowledgeConfig
  memory?: AgentMemoryConfig
  default_tools?: AgentDefaultToolsConfig
  system_message?: AgentSystemMessageConfig
}

export interface ChatEntry {
  message: {
    role: 'user' | 'system' | 'tool' | 'assistant'
    content: string
    created_at: number
  }
  response: {
    content: string
    tools?: ToolCall[]
    extra_data?: {
      reasoning_steps?: ReasoningSteps[]
      reasoning_messages?: ReasoningMessage[]
      references?: ReferenceData[]
    }
    images?: ImageData[]
    videos?: VideoData[]
    audio?: AudioData[]
    response_audio?: {
      transcript?: string
    }
    created_at: number
  }
}
