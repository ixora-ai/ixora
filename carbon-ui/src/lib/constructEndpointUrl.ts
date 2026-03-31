export const constructEndpointUrl = (
  value: string | null | undefined
): string => {
  if (!value) return ''

  if (value.startsWith('http://') || value.startsWith('https://')) {
    return value
  }

  // Check if the endpoint is localhost or an IP address
  if (
    value.startsWith('localhost') ||
    /^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/.test(value)
  ) {
    return `http://${value}`
  }

  // For all other cases, default to HTTPS
  return `https://${value}`
}
