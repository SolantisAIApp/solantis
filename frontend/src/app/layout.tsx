import type { Metadata } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import { ThemeProvider } from 'next-themes';
import Image from 'next/image';
import './globals.css';
import { QueryProvider } from '@/components/providers/query-provider';

const geistSans = Geist({
  variable: '--font-geist-sans',
  subsets: ['latin'],
});

const geistMono = Geist_Mono({
  variable: '--font-geist-mono',
  subsets: ['latin'],
});

export const metadata: Metadata = {
  title: 'Horizon - Recover True Missing Values',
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
        className={`${geistSans.variable} ${geistMono.variable} antialiased`}
      >
        <ThemeProvider attribute='class' defaultTheme='system' enableSystem>
          <QueryProvider>
            <div className='flex min-h-screen flex-col items-center p-6'>
              <div className='flex flex-1 items-center'>
                <Image
                  src='/horizon_text_logo.svg'
                  alt='Horizon'
                  width={240}
                  height={96}
                  priority
                />
              </div>
              <div className='flex w-full max-w-2xl flex-1 items-start pb-8'>
                {children}
              </div>
            </div>
          </QueryProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
