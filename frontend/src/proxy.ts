import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';

// Resolve the consent mode from the visitor's country and expose it to the
// client via a non-HttpOnly `cc-mode` cookie. The cookie banner reads it to
// decide whether analytics defaults to opt-in (blocked until accept) or
// opt-out (runs until declined).

// Strict opt-in jurisdictions: EEA (EU27 + EEA EFTA), UK, Switzerland, Brazil.
const OPT_IN_COUNTRIES = new Set([
  // EU 27
  'AT',
  'BE',
  'BG',
  'HR',
  'CY',
  'CZ',
  'DK',
  'EE',
  'FI',
  'FR',
  'DE',
  'GR',
  'HU',
  'IE',
  'IT',
  'LV',
  'LT',
  'LU',
  'MT',
  'NL',
  'PL',
  'PT',
  'RO',
  'SK',
  'SI',
  'ES',
  'SE',
  // EEA EFTA
  'IS',
  'LI',
  'NO',
  // UK, Switzerland, Brazil, Channel Islands
  'GB',
  'CH',
  'BR',
  'JE',
  'GG',
]);

export function proxy(request: NextRequest) {
  const response = NextResponse.next();

  // Set solantis_device to a fresh UUID if the browser doesn't have one yet.
  if (!request.cookies.has('solantis_device')) {
    response.cookies.set('solantis_device', crypto.randomUUID(), {
      path: '/',
      httpOnly: false,
      sameSite: 'lax',
      secure: request.nextUrl.protocol === 'https:',
      maxAge: 60 * 60 * 24 * 365 * 10, // persist for 10 years
    });
  }

  // Vercel injects this header; absent locally and for unknown geo.
  const country = request.headers.get('x-vercel-ip-country');

  // Preserve manually set cc-mode in local dev (no header).
  if (!country && request.cookies.has('cc-mode')) {
    return response;
  }

  // Default to opt-in when the country is unknown (safest stance).
  const mode = !country || OPT_IN_COUNTRIES.has(country) ? 'opt-in' : 'opt-out';

  response.cookies.set('cc-mode', mode, {
    path: '/',
    httpOnly: false,
    sameSite: 'lax',
    maxAge: 60 * 60 * 24 * 180,
  });

  return response;
}

export const config = {
  // Run on page navigations only; skip API routes, Next internals, and assets.
  matcher: [
    '/((?!api|_next/static|_next/image|favicon.ico|icon.png|robots.txt|sitemap.xml).*)',
  ],
};
