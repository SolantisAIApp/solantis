import type { Metadata } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import Image from 'next/image';
import './globals.css';
import { QueryProvider } from '@/components/providers/query-provider';
import PageTransition from '@/components/page-transition';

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
    <html lang='en'>
      <body
        className={`${geistSans.variable} ${geistMono.variable} antialiased`}
      >
        <QueryProvider>
          <div className='flex min-h-screen flex-col items-center justify-start gap-12 p-8 pt-16'>
            <Image
              src='/horizon_text_logo.svg'
              alt='Horizon'
              width={240}
              height={96}
              priority
            />
            <PageTransition>{children}</PageTransition>
          </div>
        </QueryProvider>
      </body>
    </html>
  );
}
