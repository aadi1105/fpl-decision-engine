import * as React from 'react';
import { Loader2 } from 'lucide-react';
import { cn } from '@/lib/cn';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'warning' | 'danger';
export type ButtonSize = 'sm' | 'md' | 'lg';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  readonly variant?: ButtonVariant;
  readonly size?: ButtonSize;
  readonly loading?: boolean;
}

const variantClasses: Record<ButtonVariant, string> = {
  primary:
    'bg-[#29bf80] text-[#06150e] font-extrabold border border-[#29bf80] hover:bg-[#3fd697] active:bg-[#22a870]',
  secondary:
    'bg-[#1b231e] text-[#f2efe9] border border-[#f2efe9]/[0.14] shadow-[inset_0_1px_0_rgba(242,239,233,0.06)] hover:border-[#f2efe9]/[0.28] hover:bg-[#232d27]',
  ghost:
    'bg-transparent text-[#b3beb7] border border-transparent hover:bg-[#f2efe9]/[0.06] hover:text-[#f2efe9]',
  warning:
    'bg-[#dfa946]/14 text-[#ebc274] border border-[#dfa946]/42 hover:bg-[#dfa946]/22 hover:border-[#dfa946]/62',
  danger:
    'bg-[#e05263]/14 text-[#f39aa4] border border-[#e05263]/42 hover:bg-[#e05263]/22 hover:border-[#e05263]/62',
};

const sizeClasses: Record<ButtonSize, string> = {
  sm: 'h-8 px-3 text-[13px] rounded-[6px] gap-1.5',
  md: 'h-9 px-3.5 text-[13.5px] rounded-[7px] gap-2',
  lg: 'h-10 px-4 text-[14.5px] rounded-[7px] gap-2',
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    className,
    variant = 'secondary',
    size = 'md',
    loading = false,
    disabled,
    children,
    type = 'button',
    ...props
  },
  ref,
) {
  const isDisabled = disabled || loading;

  return (
    <button
      ref={ref}
      type={type}
      data-slot="button"
      disabled={isDisabled}
      aria-busy={loading || undefined}
      className={cn(
        'inline-flex items-center justify-center font-body font-bold tracking-[-0.005em] transition-colors duration-150 select-none cursor-pointer whitespace-nowrap',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#29bf80]/75 focus-visible:ring-offset-2 focus-visible:ring-offset-[#090c0a]',
        'disabled:opacity-50 disabled:cursor-not-allowed',
        variantClasses[variant],
        sizeClasses[size],
        className,
      )}
      {...props}
    >
      {loading && <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" aria-hidden="true" />}
      {children}
    </button>
  );
});

export interface IconButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  readonly label: string;
  readonly variant?: ButtonVariant;
  readonly size?: ButtonSize;
}

const iconSizeClasses: Record<ButtonSize, string> = {
  sm: 'h-7 w-7 rounded-[6px]',
  md: 'h-9 w-9 rounded-[7px]',
  lg: 'h-10 w-10 rounded-[7px]',
};

export const IconButton = React.forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { className, label, variant = 'ghost', size = 'md', type = 'button', children, ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      data-slot="icon-button"
      aria-label={label}
      title={props.title ?? label}
      className={cn(
        'inline-flex items-center justify-center transition-colors duration-150 select-none cursor-pointer shrink-0',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#29bf80]/75 focus-visible:ring-offset-2 focus-visible:ring-offset-[#090c0a]',
        'disabled:opacity-40 disabled:cursor-not-allowed',
        variantClasses[variant],
        iconSizeClasses[size],
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
});
