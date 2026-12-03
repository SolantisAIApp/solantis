// Reusable Framer Motion animation variants, following the design system's
// motion rules (design-system-reference.html)

// the smooth curve every expand uses, speeding up and slowing down softly;
// the same values as --ease-smooth and --duration-* in src/app/globals.css,
// which the CSS animations use
export const EASE_SMOOTH = [0.25, 0.1, 0.25, 1] as const;

// the speeds in seconds: fast for hovers and presses, expand for every part
// that opens and closes
export const DURATION = {
  fast: 0.15,
  expand: 0.25,
} as const;

// page entrances: a 20 px slide up over half a second (motion-reference.html)
export const fadeIn = {
  initial: { opacity: 0 },
  animate: { opacity: 1 },
  exit: { opacity: 0 },
  transition: { duration: 0.3 },
};

export const slideUp = {
  initial: { opacity: 0, y: 20 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -20 },
  transition: { duration: 0.5, ease: 'easeOut' as const },
};

// content that opens and closes in place, e.g. a collapsible section
export const slideOpen = {
  initial: { height: 0, opacity: 0 },
  animate: { height: 'auto', opacity: 1 },
  exit: { height: 0, opacity: 0 },
  transition: { duration: DURATION.expand, ease: EASE_SMOOTH },
};

export const scaleSpring = {
  initial: { opacity: 0, scale: 0.95 },
  animate: { opacity: 1, scale: 1 },
  exit: { opacity: 0, scale: 0.95 },
  transition: { duration: 0.4, type: 'spring', stiffness: 300, damping: 30 },
};
