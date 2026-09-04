import { useCallback } from 'react'
import { toast } from 'sonner'

import { useStore } from '../store'

import { AgentDetails, TeamDetails, type ChatMessage } from '@/types/os'
import { getAgentsAPI, getStatusAPI, getTeamsAPI } from '@/api/os'
import { useQueryState } from 'nuqs'

/** Skip refetching agents/teams if data was fetched within this window (ms) */
const STALE_THRESHOLD_MS = 30_000

const useChatActions = () => {
  const { chatInputRef } = useStore()
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const [, setSessionId] = useQueryState('session')
  const setMessages = useStore((state) => state.setMessages)
  const setIsEndpointActive = useStore((state) => state.setIsEndpointActive)
  const setIsEndpointLoading = useStore((state) => state.setIsEndpointLoading)
  const setAgents = useStore((state) => state.setAgents)
  const setTeams = useStore((state) => state.setTeams)
  const setAgentsFetchedAt = useStore((state) => state.setAgentsFetchedAt)
  const setTeamsFetchedAt = useStore((state) => state.setTeamsFetchedAt)
  const setSelectedModel = useStore((state) => state.setSelectedModel)
  const setMode = useStore((state) => state.setMode)
  const [agentId, setAgentId] = useQueryState('agent')
  const [teamId, setTeamId] = useQueryState('team')
  const [, setDbId] = useQueryState('db_id')

  const getStatus = useCallback(async () => {
    try {
      const status = await getStatusAPI(selectedEndpoint, authToken)
      return status
    } catch {
      return 503
    }
  }, [selectedEndpoint, authToken])

  const getAgents = useCallback(async () => {
    try {
      const agents = await getAgentsAPI(selectedEndpoint, authToken)
      return agents
    } catch {
      toast.error('Error fetching agents')
      return []
    }
  }, [selectedEndpoint, authToken])

  const getTeams = useCallback(async () => {
    try {
      const teams = await getTeamsAPI(selectedEndpoint, authToken)
      return teams
    } catch {
      toast.error('Error fetching teams')
      return []
    }
  }, [selectedEndpoint, authToken])

  const clearChat = useCallback(() => {
    setMessages([])
    setSessionId(null)
    // Reset streaming state when clearing chat
    useStore.getState().setIsStreaming(false)
    useStore.getState().setIsPaused(false)
    useStore.getState().setCurrentRunId(null)
    useStore.getState().setAbortController(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const focusChatInput = useCallback(() => {
    setTimeout(() => {
      requestAnimationFrame(() => chatInputRef?.current?.focus())
    }, 0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const addMessage = useCallback(
    (message: ChatMessage) => {
      setMessages((prevMessages) => [...prevMessages, message])
    },
    [setMessages]
  )

  /**
   * Check the endpoint and (re)load agents/teams into the store when they are
   * missing or stale. Pages that only read `agents`/`teams` call this directly;
   * `initialize` adds the chat-specific agent/team selection on top.
   * Resolves to null when the endpoint is unreachable.
   */
  const loadEntities = useCallback(async () => {
    setIsEndpointLoading(true)
    try {
      const status = await getStatus()
      if (status !== 200) {
        setIsEndpointActive(false)
        return null
      }
      setIsEndpointActive(true)

      const now = Date.now()
      const state = useStore.getState()

      const agentsStale =
        state.agents.length === 0 ||
        !state.agentsFetchedAt ||
        now - state.agentsFetchedAt > STALE_THRESHOLD_MS
      const teamsStale =
        state.teams.length === 0 ||
        !state.teamsFetchedAt ||
        now - state.teamsFetchedAt > STALE_THRESHOLD_MS

      let teams: TeamDetails[] = state.teams
      if (teamsStale) {
        teams = await getTeams()
        setTeams(teams)
        setTeamsFetchedAt(Date.now())
      }

      let agents: AgentDetails[] = state.agents
      if (agentsStale) {
        agents = await getAgents()
        setAgents(agents)
        setAgentsFetchedAt(Date.now())
      }

      return { agents, teams }
    } catch (error) {
      console.error('Error loading agents/teams:', error)
      setIsEndpointActive(false)
      setAgents([])
      setTeams([])
      setAgentsFetchedAt(null)
      setTeamsFetchedAt(null)
      return null
    } finally {
      setIsEndpointLoading(false)
    }
  }, [
    getStatus,
    getAgents,
    getTeams,
    setIsEndpointActive,
    setIsEndpointLoading,
    setAgents,
    setTeams,
    setAgentsFetchedAt,
    setTeamsFetchedAt
  ])

  const initialize = useCallback(async () => {
    const loaded = await loadEntities()
    if (!loaded) {
      setMode('agent')
      setSelectedModel('')
      setAgentId(null)
      setTeamId(null)
      return
    }
    const { agents, teams } = loaded

    if (!agentId && !teamId) {
      const currentMode = useStore.getState().mode

      if (currentMode === 'team' && teams.length > 0) {
        const firstTeam = teams[0]
        setTeamId(firstTeam.id)
        setSelectedModel(firstTeam.model?.provider || '')
        setDbId(firstTeam.db_id || '')
        setAgentId(null)
      } else if (currentMode === 'agent' && agents.length > 0) {
        const firstAgent = agents[0]
        setMode('agent')
        setAgentId(firstAgent.id)
        setSelectedModel(firstAgent.model?.model || '')
        setDbId(firstAgent.db_id || '')
      }
    } else {
      if (agentId) {
        const agent = agents.find((a) => a.id === agentId)
        if (agent) {
          setMode('agent')
          setSelectedModel(agent.model?.model || '')
          setDbId(agent.db_id || '')
          setTeamId(null)
        } else if (agents.length > 0) {
          const firstAgent = agents[0]
          setMode('agent')
          setAgentId(firstAgent.id)
          setSelectedModel(firstAgent.model?.model || '')
          setDbId(firstAgent.db_id || '')
          setTeamId(null)
        }
      } else if (teamId) {
        const team = teams.find((t) => t.id === teamId)
        if (team) {
          setMode('team')
          setSelectedModel(team.model?.provider || '')
          setDbId(team.db_id || '')
          setAgentId(null)
        } else if (teams.length > 0) {
          const firstTeam = teams[0]
          setMode('team')
          setTeamId(firstTeam.id)
          setSelectedModel(firstTeam.model?.provider || '')
          setDbId(firstTeam.db_id || '')
          setAgentId(null)
        }
      }
    }
    return { agents, teams }
  }, [
    loadEntities,
    setAgentId,
    setSelectedModel,
    setMode,
    setTeamId,
    setDbId,
    agentId,
    teamId
  ])

  return {
    clearChat,
    addMessage,
    getAgents,
    focusChatInput,
    getTeams,
    loadEntities,
    initialize
  }
}

export default useChatActions
