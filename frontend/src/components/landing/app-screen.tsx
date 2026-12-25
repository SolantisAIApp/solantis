/*
  AppScreen — a photo of one of the app's real screens in the page's theme. A
  phone gets its own, narrower photo, so the text in it stays readable. The
  photos are public/landing/{name}-{desktop,phone}-{light,dark}.webp.
*/

import { getImageProps } from 'next/image';
import { cn } from '@/lib/utils';

// the width every screen was photographed at
const DESKTOP_WIDTH = 800;
const PHONE_WIDTH = 402;

export interface AppScreenProps {
  name: 'upload' | 'plan' | 'filling' | 'result';
  // what the screen shows, for screen readers
  alt: string;
  desktopHeight: number;
  phoneHeight: number;
  // the width the photo is shown at on desktop, e.g. "576px"
  desktopSize: string;
  className?: string;
  imageClassName?: string;
}

function ThemedScreen({
  name,
  alt,
  desktopHeight,
  phoneHeight,
  desktopSize,
  className,
  imageClassName,
  theme,
}: AppScreenProps & { theme: 'light' | 'dark' }) {
  const { props: phoneProps } = getImageProps({
    src: `/landing/${name}-phone-${theme}.webp`,
    width: PHONE_WIDTH,
    height: phoneHeight,
    alt,
    quality: 90,
    sizes: '100vw',
  });
  const { props: desktopProps } = getImageProps({
    src: `/landing/${name}-desktop-${theme}.webp`,
    width: DESKTOP_WIDTH,
    height: desktopHeight,
    alt,
    quality: 90,
    sizes: desktopSize,
  });
  return (
    <picture
      className={cn(
        className,
        theme === 'light' ? 'dark:hidden' : 'hidden dark:block'
      )}
    >
      <source
        media='(max-width: 767px)'
        srcSet={phoneProps.srcSet}
        sizes={phoneProps.sizes}
        width={PHONE_WIDTH}
        height={phoneHeight}
      />
      {/* eslint-disable-next-line jsx-a11y/alt-text -- alt is in the props */}
      <img {...desktopProps} className={cn('w-full', imageClassName)} />
    </picture>
  );
}

export function AppScreen(props: AppScreenProps) {
  return (
    <>
      <ThemedScreen {...props} theme='light' />
      <ThemedScreen {...props} theme='dark' />
    </>
  );
}
