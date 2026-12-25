import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  /* config options here */
  reactCompiler: true,
  // 90 keeps the small text in the landing page's screens sharp
  images: { qualities: [75, 90] },
};

export default nextConfig;
