import type { NextConfig } from 'next'
import path from 'path'

const nextConfig: NextConfig = {
  devIndicators: false,
  transpilePackages: ['@carbon/react', '@carbon/ibm-products', '@carbon/icons-react'],
  sassOptions: {
    // Allow Carbon SCSS to resolve ~@ibm/plex font paths via loadPaths
    loadPaths: [path.resolve('./node_modules')],
    silenceDeprecations: ['legacy-js-api'],
  },
}

export default nextConfig
