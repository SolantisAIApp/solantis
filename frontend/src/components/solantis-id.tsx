'use client';

/*
  The visitor's own Solantis id with a copy button, on the privacy policy
  page, so a deletion request can name their data.
*/

import { useEffect, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { getMyId } from '@/lib/api/get-my-id';

type IdState =
  | { kind: 'loading' }
  | { kind: 'found'; userId: string }
  | { kind: 'none' }
  | { kind: 'error' };

export default function SolantisId() {
  const [idState, setIdState] = useState<IdState>({ kind: 'loading' });
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    getMyId()
      .then((userId) =>
        setIdState(userId ? { kind: 'found', userId } : { kind: 'none' })
      )
      .catch(() => setIdState({ kind: 'error' }));
  }, []);

  const copyId = async (userId: string) => {
    await navigator.clipboard.writeText(userId);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  if (idState.kind === 'none') {
    return (
      <p className='text-foreground'>
        You have no Solantis id yet, because you have not started a run.
      </p>
    );
  }
  if (idState.kind === 'error') {
    return (
      <p className='text-foreground'>
        Your Solantis id could not be loaded. Reload the page to try again.
      </p>
    );
  }
  return (
    <div className='flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card px-4 py-3'>
      <span className='text-sm font-semibold text-foreground'>
        Your Solantis id
      </span>
      <code className='min-w-0 flex-1 break-all font-mono text-xs text-foreground'>
        {idState.kind === 'found' ? idState.userId : '…'}
      </code>
      <Button
        variant='outline'
        size='sm'
        disabled={idState.kind !== 'found'}
        onClick={() => {
          if (idState.kind === 'found') copyId(idState.userId);
        }}
      >
        {copied ? <Check className='size-4' /> : <Copy className='size-4' />}
        {copied ? 'Copied' : 'Copy'}
      </Button>
    </div>
  );
}
