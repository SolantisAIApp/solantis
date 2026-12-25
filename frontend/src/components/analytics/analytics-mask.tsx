/*
  AnalyticsMask — hides what the user's dataset holds from Amplitude: the
  class hides the text in session replays, the attributes hide it in the
  events of clicks. The page and its layout don't change.
*/

export function AnalyticsMask({ children }: { children: React.ReactNode }) {
  return (
    <span
      className='amp-mask contents'
      data-amp-mask=''
      data-amp-mask-attributes='aria-label'
    >
      {children}
    </span>
  );
}
