import * as React from 'react';

import { cn } from '@/lib/utils';

function Input({
  className,
  type,
  onChange,
  ...props
}: React.ComponentProps<'input'>) {
  const [hasFile, setHasFile] = React.useState(false);

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (type === 'file') {
      setHasFile(e.target.files !== null && e.target.files.length > 0);
    }
    onChange?.(e);
  };

  return (
    <input
      type={type}
      data-slot='input'
      className={cn(
        'file:text-brand-accent file:cursor-pointer placeholder:text-muted-foreground selection:bg-primary selection:text-primary-foreground dark:bg-input/30 border-input h-9 w-full min-w-0 rounded-md border bg-transparent px-3 py-1 text-base shadow-xs transition-[color,box-shadow] outline-none file:inline-flex file:h-7 file:border-0 file:bg-transparent file:text-sm file:font-medium disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50 md:text-sm',
        'focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]',
        'aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive',
        type === 'file' ? 'cursor-pointer' : '',
        type === 'file' && !hasFile ? 'text-transparent' : '',
        className
      )}
      onChange={handleChange}
      {...props}
    />
  );
}

export { Input };
