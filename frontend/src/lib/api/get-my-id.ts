// Client for GET /me: reads the visitor's own Solantis id, which sits in a
// cookie the page can't read, so a deletion request can name it.

import { getDeviceHeader } from '@/lib/cookies';

// the visitor's id; null when they never started a run and have none
export async function getMyId(): Promise<string | null> {
  // credentials: 'include' sends the solantis_user cookie; the device
  // header covers browsers that block cross-site cookies
  const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL}/me`, {
    credentials: 'include',
    headers: { ...getDeviceHeader() },
  });
  // the backend answers 403 to a visitor without an id and never makes one
  if (res.status === 403) return null;
  if (!res.ok) throw new Error(`Request failed: ${res.status}`);
  const body: { user_id: string } = await res.json();
  return body.user_id;
}
