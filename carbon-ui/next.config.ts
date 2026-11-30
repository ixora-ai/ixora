import type { NextConfig } from 'next'

const nextConfig: NextConfig = {
  devIndicators: false,
  transpilePackages: ['@carbon/react', '@carbon/icons-react'],
}

export default nextConfig
