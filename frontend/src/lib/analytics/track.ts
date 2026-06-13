// Thin wrapper around amplitude.track that no-ops when Amplitude
// isn't ready (consent not yet granted, withdrawn, or env vars unset
// on local dev). Call sites stay unaware of consent state — this is
// the single gate, so we don't sprinkle `if (consented)` across every
// instrumented component.
import { track as amplitudeTrack } from '@amplitude/unified';

let ready = false;

// Toggled by the consent sync: true once Amplitude inits after consent,
// false again if the user later revokes.
export function setAmplitudeReady(value: boolean): void {
  ready = value;
}

export function track(event: string, props?: Record<string, unknown>): void {
  if (!ready) return;
  amplitudeTrack(event, props);
}
