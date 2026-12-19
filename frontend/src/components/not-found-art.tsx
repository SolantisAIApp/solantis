/*
  NotFoundArt — the 404 illustration: Solantis's own T-rex in the brand
  gradient, its tiny arm reaching for an empty "404" cell just out of
  reach. Its animations stop when the user asks for reduced motion.
*/

export function NotFoundArt() {
  return (
    <svg
      aria-hidden
      width='230'
      height='170'
      viewBox='0 0 230 170'
      className='mx-auto mt-8 block overflow-visible'
    >
      <defs>
        <linearGradient
          id='rex'
          gradientUnits='userSpaceOnUse'
          x1='10'
          y1='40'
          x2='190'
          y2='160'
        >
          <stop offset='0' stopColor='var(--brand-1)' />
          <stop offset='.5' stopColor='var(--brand-2)' />
          <stop offset='1' stopColor='var(--brand-4)' />
        </linearGradient>
        <radialGradient id='rexGlow'>
          <stop offset='0' stopColor='var(--brand-2)' stopOpacity='.45' />
          <stop offset='1' stopColor='var(--brand-2)' stopOpacity='0' />
        </radialGradient>
      </defs>
      <ellipse cx='115' cy='100' rx='105' ry='70' fill='url(#rexGlow)' />
      <rect
        x='8'
        y='152'
        width='214'
        height='3'
        rx='1.5'
        fill='var(--primary)'
        opacity='.7'
      />
      <g fill='url(#rex)'>
        <path d='M14 112 Q50 92 88 98 L90 120 Q52 124 14 112 Z' />
        <ellipse cx='104' cy='112' rx='32' ry='25' />
        <rect x='116' y='70' width='26' height='36' rx='10' />
        <rect x='114' y='46' width='62' height='36' rx='15' />
        <rect x='92' y='126' width='14' height='26' rx='6' />
        <rect x='112' y='126' width='14' height='26' rx='6' />
        <rect x='86' y='146' width='22' height='8' rx='4' />
        <rect x='108' y='146' width='22' height='8' rx='4' />
        <path
          d='M70 92 l6 -9 l5 8 z M84 88 l6 -9 l5 8 z M98 88 l6 -9 l5 8 z'
          opacity='.8'
        />
      </g>
      <path
        d='M148 73 H174'
        stroke='var(--brand-ink)'
        strokeWidth='2.4'
        strokeLinecap='round'
      />
      <circle cx='160' cy='60' r='4.2' fill='var(--brand-ink)' />
      <circle cx='161.4' cy='58.6' r='1.3' fill='var(--primary-foreground)' />
      <g className='origin-[134px_102px] animate-[rex-reach_1.6s_ease-in-out_infinite] motion-reduce:animate-none'>
        <path
          d='M134 102 L146 93'
          stroke='url(#rex)'
          strokeWidth='6'
          strokeLinecap='round'
        />
        <path
          d='M146 93 l4 -3 M146 93 l5 0'
          stroke='url(#rex)'
          strokeWidth='2.2'
          strokeLinecap='round'
        />
      </g>
      <rect
        x='166'
        y='86'
        width='40'
        height='20'
        rx='6'
        fill='none'
        stroke='var(--brand-accent)'
        strokeWidth='1.8'
        strokeDasharray='4 3'
        className='animate-[rex-cell_2.4s_ease-in-out_infinite] motion-reduce:animate-none'
      />
      <text
        x='186'
        y='100.5'
        textAnchor='middle'
        fontSize='12'
        fill='var(--brand-accent)'
        className='font-mono'
      >
        404
      </text>
    </svg>
  );
}
