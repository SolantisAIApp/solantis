import type { Metadata } from 'next';
import { Plus_Jakarta_Sans, Oxanium, Geist_Mono } from 'next/font/google';
import { ThemeProvider } from 'next-themes';
import { Analytics } from '@vercel/analytics/next';
import './globals.css';
import { QueryProvider } from '@/components/providers/query-provider';
import { StepProvider } from '@/components/providers/step-provider';
import Navbar from '@/components/navbar';
import CookiebotScript from '@/lib/analytics/cookiebot';
import AmplitudeProvider from '@/lib/analytics/amplitude';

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

export const metadata: Metadata = {
  title: 'Solantis - Recover True Missing Values',
  description: 'AI-powered data imputation for missing values',
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang='en' suppressHydrationWarning>
      <body
        className={`${plusJakarta.variable} ${oxanium.variable} ${geistMono.variable} antialiased`}
      >
        <CookiebotScript />
        <AmplitudeProvider />
        <Analytics />
        <ThemeProvider attribute='class' defaultTheme='system' enableSystem>
          <QueryProvider>
            <StepProvider>
              <div className='flex h-screen flex-col overflow-hidden'>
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
