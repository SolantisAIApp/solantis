import type { Metadata, Viewport } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import { ThemeProvider } from 'next-themes';
import { Analytics } from '@vercel/analytics/next';
import { MotionConfig } from 'framer-motion';
import './globals.css';
import CookieConsentBanner from '@/lib/analytics/cookie-consent';
import { SITE_DESCRIPTION, SITE_URL } from '@/lib/site/site-config';

// the design system's one family: Geist for all text, Geist Mono for the
// user's data (design-system-reference.html)
const geist = Geist({
  variable: '--font-geist',
  subsets: ['latin'],
});

const geistMono = Geist_Mono({
  variable: '--font-geist-mono',
  subsets: ['latin'],
});

// the link preview takes each page's title, and its image from
// opengraph-image.png; each page sets its own canonical address, because one
// set here would name the landing page as the address of every page
export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: { default: 'Solantis', template: '%s | Solantis' },
  description: SITE_DESCRIPTION,
  openGraph: { type: 'website', siteName: 'Solantis', locale: 'en_US' },
};

// cover lets the page use the safe area values of phones with a home bar
export const viewport: Viewport = {
  viewportFit: 'cover',
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang='en'
      className='motion-safe:scroll-smooth'
      data-scroll-behavior='smooth'
      suppressHydrationWarning
    >
      <body className={`${geist.variable} ${geistMono.variable} antialiased`}>
        <CookieConsentBanner />
        <Analytics />
        <ThemeProvider attribute='class' defaultTheme='system' enableSystem>
          {/* no slide or glide when the user's system asks for less
              motion */}
          <MotionConfig reducedMotion='user'>{children}</MotionConfig>
        </ThemeProvider>
      </body>
    </html>
  );
}
