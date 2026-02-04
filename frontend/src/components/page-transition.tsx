'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { usePathname } from 'next/navigation';
import { pageTransition } from '@/lib/animations/motion-variants';

const PageTransition = ({ children }: { children: React.ReactNode }) => {
  const pathname = usePathname();

  return (
    <AnimatePresence mode='wait' initial={false}>
      {/* @ts-expect-error - ease string literal inferred as string, same as other motion variants */}
      <motion.div key={pathname} {...pageTransition} className='w-full'>
        {children}
      </motion.div>
    </AnimatePresence>
  );
};

export default PageTransition;
