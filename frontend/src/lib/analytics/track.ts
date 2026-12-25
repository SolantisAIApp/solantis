// Thin wrapper around amplitude.track that no-ops when Amplitude
// isn't ready (consent not yet granted, withdrawn, or env vars unset
// on local dev). Call sites stay unaware of consent state — this is
// the single gate, so we don't sprinkle `if (consented)` across every
// instrumented component.
import { track as amplitudeTrack } from '@amplitude/unified';

let ready = false;
// what waits for the visitor's consent, in the order it was added
const waitingCallbacks = new Set<() => void>();

// Toggled by the consent sync: true once Amplitude inits after consent,
// false again if the user later revokes.
export function setAmplitudeReady(value: boolean): void {
  ready = value;
  if (!ready) return;
  const callbacks = [...waitingCallbacks];
  waitingCallbacks.clear();
  callbacks.forEach((callback) => callback());
}

/**
 * Run a callback once events can be sent.
 *
 * @param callback Runs at once when the visitor already accepted analytics,
 *   else when they accept. It never runs if they decline.
 * @returns A function that stops waiting.
 */
export function whenTrackingStarts(callback: () => void): () => void {
  if (ready) {
    callback();
  } else {
    waitingCallbacks.add(callback);
  }
  return () => {
    waitingCallbacks.delete(callback);
  };
}

export function track(event: string, props?: Record<string, unknown>): void {
  if (!ready) return;
  amplitudeTrack(event, props);
}
