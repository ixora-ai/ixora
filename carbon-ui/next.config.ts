import type { NextConfig } from 'next'
import path from 'path'

const BACKEND_URL = process.env.NEXT_PUBLIC_BACKEND_URL || 'http://localhost:8000'

const nextConfig: NextConfig = {
  devIndicators: false,
  transpilePackages: [
    '@carbon/react',
    '@carbon/ibm-products',
    '@carbon/icons-react',
    '@carbon/charts',
    '@carbon/charts-react',
  ],
  sassOptions: {
    // Allow Carbon SCSS to resolve ~@ibm/plex font paths via loadPaths
    loadPaths: [path.resolve('./node_modules')],
    silenceDeprecations: ['legacy-js-api'],
  },
  async rewrites() {
    return [
      {
        // Proxy /api/backend/* → backend root
        // e.g. /api/backend/agents → http://localhost:8000/agents
        source: '/api/backend/:path*',
        destination: `${BACKEND_URL}/:path*`,
      },
    ]
  },
}

export default nextConfig
