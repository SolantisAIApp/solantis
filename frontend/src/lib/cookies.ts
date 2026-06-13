// Synchronous cookie reader for client components.
// `document.cookie` is a single semicolon-delimited string of all
// non-HttpOnly cookies for the current origin, e.g.
// "solantis_device=abc-123; theme=dark". We split on "; " and find
// the entry whose prefix matches `${name}=` — that's our match.
// Returns null on SSR (no document) or when the cookie is absent.
export function readCookie(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const match = document.cookie
    .split('; ')
    .find((row) => row.startsWith(`${name}=`));
  // slice past "name=" and decode in case the value was URL-encoded
  return match ? decodeURIComponent(match.slice(name.length + 1)) : null;
}

// Forwards solantis_device to the backend, which can't read the
// frontend-domain cookie cross-site.
export function getDeviceHeader(): Record<string, string> {
  const id = readCookie('solantis_device');
  return id ? { 'X-Solantis-Device': id } : {};
}
