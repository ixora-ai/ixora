// Maps provider names to display-friendly labels. Carbon UI uses text labels, not custom icons.
const PROVIDER_LABEL_MAP: Record<string, string> = {
  aws: 'AWS',
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  mistral: 'Mistral',
  gemini: 'Gemini',
  azure: 'Azure',
  groq: 'Groq',
  fireworks: 'Fireworks',
  deepseek: 'DeepSeek',
  cohere: 'Cohere',
  ollama: 'Ollama',
  xai: 'xAI'
}

export const getProviderIcon = (provider: string): string | null => {
  if (!provider) return null
  const normalizedProvider = provider.toLowerCase()
  return (
    Object.entries(PROVIDER_LABEL_MAP).find(([key]) =>
      normalizedProvider.includes(key)
    )?.[1] ?? null
  )
}

export const getProviderLabel = (provider: string): string => {
  if (!provider) return '-'
  const normalizedProvider = provider.toLowerCase()
  return (
    Object.entries(PROVIDER_LABEL_MAP).find(([key]) =>
      normalizedProvider.includes(key)
    )?.[1] ?? provider
  )
}
