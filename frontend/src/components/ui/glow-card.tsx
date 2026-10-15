/*
  GlowCard — the area around a page's main card, with a soft blurred glow
  behind it that fades into the page. It reaches 40px past the page
  column on each side from tablet width up.
*/

interface GlowCardProps {
  // 'brand' glows in the logo's colors, 'error' in error rose to amber
  tone?: 'brand' | 'error';
  children: React.ReactNode;
}

export function GlowCard({ tone = 'brand', children }: GlowCardProps) {
  return (
    <div className='relative isolate p-3 sm:-mx-10 sm:px-6 sm:py-5'>
      {/* the gradients are stored in globals.css */}
      <div
        aria-hidden
        className='absolute inset-0 -z-10 rounded-3xl blur-2xl'
        style={{
          backgroundImage:
            tone === 'error'
              ? 'var(--error-glow-gradient)'
              : 'var(--brand-glow-gradient)',
        }}
      />
      {children}
    </div>
  );
}
