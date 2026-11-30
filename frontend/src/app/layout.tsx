import type { Metadata, Viewport } from 'next';
import {
  Plus_Jakarta_Sans,
  Oxanium,
  Geist_Mono,
  Inter_Tight,
} from 'next/font/google';
import { ThemeProvider } from 'next-themes';
import { Analytics } from '@vercel/analytics/next';
import './globals.css';
import { QueryProvider } from '@/components/providers/query-provider';
import { StepProvider } from '@/components/providers/step-provider';
import Navbar from '@/components/navbar';
import CookieConsentBanner from '@/lib/analytics/cookie-consent';

const plusJakarta = Plus_Jakarta_Sans({
  variable: '--font-plus-jakarta',
  subsets: ['latin'],
});

const oxanium = Oxanium({
  variable: '--font-oxanium',
  subsets: ['latin'],
});

const geistMono = Geist_Mono({
  variable: '--font-geist-mono',
  subsets: ['latin'],
});

// the value proposition headline font
const interTight = Inter_Tight({
  variable: '--font-inter-tight',
  subsets: ['latin'],
  weight: ['600'],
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
      <body
        className={`${plusJakarta.variable} ${oxanium.variable} ${geistMono.variable} ${interTight.variable} antialiased`}
      >
        <CookieConsentBanner />
        <Analytics />
        <ThemeProvider attribute='class' defaultTheme='system' enableSystem>
          <QueryProvider>
            <StepProvider>
              <div className='flex h-dvh flex-col overflow-hidden'>
                <Navbar />
                <main className='flex flex-1 justify-center overflow-y-auto p-4 pt-3.5 sm:p-6 sm:pt-4'>
                  <div className='my-auto flex w-full max-w-3xl flex-col pb-[2%] lg:max-w-5xl'>
                    {children}
                  </div>
                </main>
              </div>
            </StepProvider>
          </QueryProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
