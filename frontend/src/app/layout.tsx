import type { Metadata, Viewport } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import { ThemeProvider } from 'next-themes';
import { Analytics } from '@vercel/analytics/next';
import { MotionConfig } from 'framer-motion';
import './globals.css';
import { QueryProvider } from '@/components/providers/query-provider';
import { StepProvider } from '@/components/providers/step-provider';
import Navbar from '@/components/navbar';
import CookieConsentBanner from '@/lib/analytics/cookie-consent';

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

// NOTE: first pass at the search copy — tune the title and description
// against real search terms and the input page positioning
export const metadata: Metadata = {
  title: 'Solantis - Fill Missing Values With Real Data',
  description:
    'Fill the gaps in your dataset. Solantis recovers real values from your sources, scores its confidence, and leaves a cell empty rather than guessing.',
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
    <html lang='en' suppressHydrationWarning>
      <body className={`${geist.variable} ${geistMono.variable} antialiased`}>
        <CookieConsentBanner />
        <Analytics />
        <ThemeProvider attribute='class' defaultTheme='system' enableSystem>
          <QueryProvider>
            <StepProvider>
              {/* no slide or glide when the user's system asks for less
                  motion */}
              <MotionConfig reducedMotion='user'>
                <div className='flex h-dvh flex-col overflow-hidden'>
                  <Navbar />
                  <main className='flex flex-1 flex-col overflow-y-auto px-4 pb-12 sm:px-6 sm:py-10'>
                    {children}
                  </main>
                </div>
              </MotionConfig>
            </StepProvider>
          </QueryProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
