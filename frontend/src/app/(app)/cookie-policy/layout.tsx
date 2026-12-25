import type { Metadata } from 'next';

// the page is a client component, which can't set its own title
export const metadata: Metadata = {
  title: 'Cookie policy',
  alternates: { canonical: '/cookie-policy' },
};

export default function CookiePolicyLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
