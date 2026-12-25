/*
  Section — one part of the landing page: the centered column every part
  shares, with a title and an optional line under it. The header links to
  its id.
*/

interface SectionProps {
  id: string;
  title: React.ReactNode;
  description?: string;
  children: React.ReactNode;
}

// the page's one column, 896 px wide with its side spacing around it
export const COLUMN = 'mx-auto w-full max-w-[944px] px-4 sm:px-6';

export function Section({ id, title, description, children }: SectionProps) {
  return (
    <section id={id} className='scroll-mt-14 py-12 sm:py-16'>
      <div className={COLUMN}>
        <div className='text-center'>
          <h2 className='font-heading text-[22px] leading-[1.2] font-bold tracking-[-0.015em] sm:text-[28px]'>
            {title}
          </h2>
          {description && (
            <p className='mx-auto mt-2 max-w-[68ch]'>{description}</p>
          )}
        </div>
        {children}
      </div>
    </section>
  );
}
