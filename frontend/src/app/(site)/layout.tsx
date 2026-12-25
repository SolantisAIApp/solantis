import { SiteFooter } from '@/components/landing/site-footer';
import { SiteHeader } from '@/components/landing/site-header';

// the frame of a long page: the browser's own scroll under a header that
// stays, and a footer
export default function SiteLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div className='text-[15px] leading-[1.6] sm:text-base sm:leading-[1.6]'>
      <SiteHeader />
      <main>{children}</main>
      <SiteFooter />
    </div>
  );
}
