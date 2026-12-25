import type { MetadataRoute } from 'next';
import { SITE_URL } from '@/lib/site/site-config';

// every crawler may read the public pages, also those that collect training
// data for AI models; /results/ holds the users' run pages
export default function robots(): MetadataRoute.Robots {
  return {
    rules: { userAgent: '*', allow: '/', disallow: '/results/' },
    sitemap: `${SITE_URL}/sitemap.xml`,
  };
}
