declare global {
  interface Window {
    /** The API's host port, set by app/layout.tsx before the app runs. */
    __IXORA_API_PORT__?: string
  }
}

export {}
