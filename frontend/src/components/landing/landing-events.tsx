'use client';

import { useEffect } from 'react';
import { track, whenTrackingStarts } from '@/lib/analytics/track';

const CAMPAIGN_TAGS = ['utm_source', 'utm_medium', 'utm_campaign'];

// how much of a section, or of the window, has to show for it to count
const VIEWED_SHARE = 0.5;
const THRESHOLDS = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1];

// one page load is one visit, also when the visitor comes back from /app
let isOpeningRecorded = false;

interface LandingEventsProps {
  // each section's name in Amplitude by its id on the page
  sections: Record<string, string>;
}

// sends where the visitor came from, and which sections they saw
export function LandingEvents({ sections }: LandingEventsProps) {
  useEffect(() => {
    if (isOpeningRecorded) return;
    isOpeningRecorded = true;
    const params = new URLSearchParams(window.location.search);
    const campaign = Object.fromEntries(
      CAMPAIGN_TAGS.filter((tag) => params.has(tag)).map((tag) => [
        tag,
        params.get(tag),
      ])
    );
    const source = { referrer: document.referrer || 'direct', ...campaign };
    // kept in memory only, and also sent when the visitor accepts later on
    // another page, so it isn't cancelled when this page closes
    whenTrackingStarts(() => track('Landing Page Opened', source));
  }, []);

  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const windowHeight = entry.rootBounds?.height ?? window.innerHeight;
          const isViewed =
            entry.intersectionRatio >= VIEWED_SHARE ||
            entry.intersectionRect.height >= windowHeight * VIEWED_SHARE;
          if (!isViewed) continue;
          observer.unobserve(entry.target);
          track('Section Viewed', { section: sections[entry.target.id] });
        }
      },
      { threshold: THRESHOLDS }
    );
    const stopWaiting = whenTrackingStarts(() => {
      for (const id of Object.keys(sections)) {
        const section = document.getElementById(id);
        if (section) observer.observe(section);
      }
    });
    return () => {
      stopWaiting();
      observer.disconnect();
    };
  }, [sections]);

  return null;
}
