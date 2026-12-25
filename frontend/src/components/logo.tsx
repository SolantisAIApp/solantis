/*
  Logo — the Solantis mark with its name, as both headers show it. The
  caller makes it a link.
*/

import Image from 'next/image';

export function Logo() {
  return (
    <>
      <Image
        src='/icon.png'
        alt='Solantis'
        width={28}
        height={28}
        className='h-7 w-7 sm:h-8 sm:w-8'
      />
      <span className='font-heading text-base font-bold text-foreground sm:text-[17px]'>
        Solantis
      </span>
    </>
  );
}
