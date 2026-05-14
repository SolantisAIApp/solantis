// Thin wrapper around amplitude.track that no-ops when Amplitude
// has not been initialized (consent not yet granted, or env vars
// unset on local dev). Call sites stay unaware of consent state —
// this is the single gate, so we don't sprinkle `if (consented)`
// across every instrumented component.
import { track as amplitudeTrack } from '@amplitude/unified';

let initialized = false;

export function markAmplitudeInitialized(): void {
  initialized = true;
}

export function track(event: string, props?: Record<string, unknown>): void {
  if (!initialized) return;
  amplitudeTrack(event, props);
}
