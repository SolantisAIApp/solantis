// Reusable Framer Motion animation variants, following the design system's
// motion rules (design-system-reference.html)

// the one curve: starts fast and settles softly
export const EASE_OUT = [0.2, 0.8, 0.2, 1] as const;

// the three speeds in seconds: fast for hovers and presses, base for
// expanding and appearing, slow for page changes
export const DURATION = {
  fast: 0.15,
  base: 0.22,
  slow: 0.32,
} as const;

export const fadeIn = {
  initial: { opacity: 0 },
  animate: { opacity: 1 },
  exit: { opacity: 0 },
  transition: { duration: DURATION.slow, ease: EASE_OUT },
};

export const slideUp = {
  initial: { opacity: 0, y: 20 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -20 },
  transition: { duration: DURATION.slow, ease: EASE_OUT },
};

// content that opens and closes in place, e.g. a collapsible section
export const slideOpen = {
  initial: { height: 0, opacity: 0 },
  animate: { height: 'auto', opacity: 1 },
  exit: { height: 0, opacity: 0 },
  transition: { duration: DURATION.base, ease: EASE_OUT },
};

export const scaleSpring = {
  initial: { opacity: 0, scale: 0.95 },
  animate: { opacity: 1, scale: 1 },
  exit: { opacity: 0, scale: 0.95 },
  transition: { duration: 0.4, type: 'spring', stiffness: 300, damping: 30 },
};
