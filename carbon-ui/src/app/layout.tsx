import type { Metadata } from 'next'
import { connection } from 'next/server'
import Script from 'next/script'
import { ThemeProvider } from 'next-themes'
import { NuqsAdapter } from 'nuqs/adapters/next/app'
import { Toaster } from 'sonner'
import CarbonThemeWrapper from '@/components/shell/CarbonThemeWrapper'
import './globals.css'

export const metadata: Metadata = {
  title: 'iXora',
  description: 'iXora — IBM i AI Operations Platform'
}

/**
 * The API's host port from the UI container's environment. The compose file
 * passes it the same IXORA_API_PORT it publishes the API on. Only a port
 * number passes, since the value is written into a script.
 */
function apiPortFromEnv(): string | null {
  const port = process.env.IXORA_API_PORT?.trim()
  return port && /^\d{1,5}$/.test(port) ? port : null
}

export default async function RootLayout({
  children
}: Readonly<{
  children: React.ReactNode
}>) {
  // Read the environment on each request, not once at build time: one image
  // serves every port.
  await connection()
  const port = apiPortFromEnv()

  return (
    <html lang="en" suppressHydrationWarning>
      <body>
        {port && (
          <Script id="ixora-api-port" strategy="beforeInteractive">
            {`window.__IXORA_API_PORT__ = "${port}"`}
          </Script>
        )}
        <ThemeProvider
          attribute="data-carbon-theme"
          defaultTheme="dark"
          enableSystem={false}
          themes={['light', 'dark']}
        >
          <CarbonThemeWrapper>
            <NuqsAdapter>{children}</NuqsAdapter>
          </CarbonThemeWrapper>
        </ThemeProvider>
        <Toaster />
      </body>
    </html>
  )
}
