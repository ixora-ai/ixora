import type { Metadata } from 'next'
import { ThemeProvider } from 'next-themes'
import { NuqsAdapter } from 'nuqs/adapters/next/app'
import { Toaster } from 'sonner'
import CarbonThemeWrapper from '@/components/shell/CarbonThemeWrapper'
import './globals.css'

export const metadata: Metadata = {
  title: 'iXora',
  description: 'iXora — IBM i AI Operations Platform'
}

export default function RootLayout({
  children
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body>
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
