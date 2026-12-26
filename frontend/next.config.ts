import type { NextConfig } from 'next';

// short addresses for bios and profiles, which show a link's full address;
// each leads to the landing page and names where the visitor came from
const SOURCE_BY_SHORT_PATH = {
  '/ig': 'instagram',
  '/x': 'x',
  '/yt': 'youtube',
  '/in': 'linkedin',
  '/gh': 'github',
};

const nextConfig: NextConfig = {
  /* config options here */
  reactCompiler: true,
  // 90 keeps the small text in the landing page's screens sharp
  images: { qualities: [75, 90] },
  async redirects() {
    const shortAddresses = Object.entries(SOURCE_BY_SHORT_PATH).map(
      ([shortPath, sourceName]) => ({
        source: shortPath,
        destination: `/?utm_source=${sourceName}`,
        permanent: false,
      })
    );
    return shortAddresses;
  },
};

export default nextConfig;
