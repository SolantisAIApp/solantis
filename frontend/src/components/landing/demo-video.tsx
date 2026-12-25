'use client';

/*
  DemoVideo — the video's poster, which a click replaces with the YouTube
  player. Nothing is loaded from YouTube before the click. Without
  JavaScript, the poster is a link to the video on YouTube.
*/

import { useState } from 'react';
import { Play } from 'lucide-react';
import { AppScreen } from '@/components/landing/app-screen';
import { buttonVariants } from '@/components/ui/button';
import { track } from '@/lib/analytics/track';
import { VIDEO_ID } from '@/lib/site/site-config';
import { cn } from '@/lib/utils';

export function DemoVideo() {
  const [isPlaying, setIsPlaying] = useState(false);
  return (
    // on a low window the video gets smaller, so the transcript's row under
    // it still shows without scrolling
    <div className='relative mx-auto mt-8 aspect-video overflow-hidden rounded-2xl border border-border bg-background shadow-card-glow sm:mt-12 sm:w-[clamp(480px,calc((65svh-145px)*16/9),768px)] sm:max-w-full'>
      {isPlaying ? (
        <iframe
          src={`https://www.youtube-nocookie.com/embed/${VIDEO_ID}?autoplay=1&rel=0`}
          title='Solantis demo'
          allow='autoplay; encrypted-media; fullscreen; picture-in-picture'
          allowFullScreen
          referrerPolicy='strict-origin-when-cross-origin'
          className='absolute inset-0 size-full'
        />
      ) : (
        <a
          href={`https://www.youtube.com/watch?v=${VIDEO_ID}`}
          aria-label='Watch the demo'
          onClick={(event) => {
            event.preventDefault();
            track('Demo Video Played');
            setIsPlaying(true);
          }}
          className='group absolute inset-0 outline-none'
        >
          <AppScreen
            name='filling'
            alt=''
            desktopHeight={802}
            phoneHeight={448}
            desktopSize='768px'
            imageClassName='absolute inset-0 h-full object-cover object-top opacity-60'
          />
          <span
            className={cn(
              buttonVariants({ size: 'lg' }),
              'absolute bottom-4 left-1/2 -translate-x-1/2 rounded-full group-hover:bg-primary-hover group-focus-visible:ring-[3px] group-focus-visible:ring-ring/50 sm:bottom-6 sm:text-[15px]'
            )}
          >
            <Play aria-hidden className='fill-current' />
            Watch the demo
          </span>
        </a>
      )}
    </div>
  );
}
