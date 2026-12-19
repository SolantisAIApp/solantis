import { cn } from '@/lib/utils';

interface ToggleBarOption {
  /** Display text for the option */
  label: string;
  /** Value passed to onChange when selected */
  value: string;
  /** Prevents selection when true */
  disabled?: boolean;
}

interface ToggleBarProps {
  /** Available options to toggle between */
  options: ToggleBarOption[];
  /** Currently selected value */
  value: string;
  /** Called when a new option is selected */
  onChange: (value: string) => void;
}

function ToggleBar({ options, value, onChange }: ToggleBarProps) {
  return (
    <div className='inline-flex overflow-hidden rounded-lg border border-border'>
      {options.map((option) => {
        const isActive = option.value === value;
        const isDisabled = option.disabled ?? false;

        return (
          <button
            key={option.value}
            type='button'
            disabled={isDisabled}
            onClick={() => {
              if (!isDisabled) onChange(option.value);
            }}
            className={cn(
              'cursor-pointer px-3 py-1.5 text-xs font-medium transition-colors sm:text-[15px]',
              isActive
                ? 'bg-primary text-primary-foreground'
                : 'bg-card text-muted-foreground hover:bg-muted',
              isDisabled && 'cursor-not-allowed opacity-40'
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

export { ToggleBar };
export type { ToggleBarOption, ToggleBarProps };
