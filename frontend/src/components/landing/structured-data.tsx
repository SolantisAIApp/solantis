/*
  StructuredData — the landing page's facts as JSON-LD in the schema.org
  vocabulary, for search and AI engines. Visitors don't see it.
*/

import { QUESTIONS, TRANSCRIPT } from '@/lib/site/content';
import {
  GITHUB_ORGANIZATION_URL,
  GITHUB_URL,
  LINKEDIN_URL,
  SITE_DESCRIPTION,
  SITE_URL,
  VIDEO_DURATION,
  VIDEO_ID,
  VIDEO_PLAYER_URL,
  VIDEO_TITLE,
  VIDEO_UPLOADED_AT,
} from '@/lib/site/site-config';

const AUTHOR_ID = `${SITE_URL}/#author`;

const STRUCTURED_DATA = {
  '@context': 'https://schema.org',
  '@graph': [
    { '@type': 'WebSite', name: 'Solantis', url: SITE_URL },
    {
      '@type': 'SoftwareApplication',
      name: 'Solantis',
      description: SITE_DESCRIPTION,
      url: SITE_URL,
      sameAs: GITHUB_URL,
      applicationCategory: 'BusinessApplication',
      operatingSystem: 'Web',
      offers: { '@type': 'Offer', price: 0, priceCurrency: 'USD' },
      author: { '@id': AUTHOR_ID },
    },
    {
      '@type': 'Person',
      '@id': AUTHOR_ID,
      name: 'Alexandra Hepburn',
      sameAs: [LINKEDIN_URL, GITHUB_ORGANIZATION_URL],
    },
    {
      '@type': 'VideoObject',
      name: VIDEO_TITLE,
      description: SITE_DESCRIPTION,
      thumbnailUrl: `https://i.ytimg.com/vi/${VIDEO_ID}/maxresdefault.jpg`,
      uploadDate: VIDEO_UPLOADED_AT,
      duration: VIDEO_DURATION,
      embedUrl: VIDEO_PLAYER_URL,
      transcript: TRANSCRIPT.join('\n\n'),
    },
    {
      '@type': 'FAQPage',
      mainEntity: QUESTIONS.map(({ question, answer }) => ({
        '@type': 'Question',
        name: question,
        acceptedAnswer: { '@type': 'Answer', text: answer },
      })),
    },
  ],
};

export function StructuredData() {
  // a "<" in a text could end the script tag, so it is written as its code
  const json = JSON.stringify(STRUCTURED_DATA).replaceAll('<', '\\u003c');
  return (
    <script
      type='application/ld+json'
      dangerouslySetInnerHTML={{ __html: json }}
    />
  );
}
