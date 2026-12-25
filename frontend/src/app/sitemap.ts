import type { MetadataRoute } from 'next';
import { SITE_URL } from '@/lib/site/site-config';

const PUBLIC_PATHS = ['/', '/app', '/privacy-policy', '/cookie-policy'];

export default function sitemap(): MetadataRoute.Sitemap {
  return PUBLIC_PATHS.map((path) => ({ url: `${SITE_URL}${path}` }));
}
