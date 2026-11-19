import type { NextConfig } from 'next';

const config: NextConfig = { output: 'standalone', poweredByHeader: false, devIndicators: false, productionBrowserSourceMaps: false,
  experimental: { cpus: Number(process.env.PPR_BUILD_CPUS ?? 2) } };
export default config;
