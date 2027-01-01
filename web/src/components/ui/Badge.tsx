import * as React from 'react';
import { cn } from '@/lib/cn';

export type BadgeTone =
  | 'neutral'
  | 'emerald'
  | 'cyan'
  | 'amber'
  | 'rose'
  | 'gkp'
  | 'def'
  | 'mid'
  | 'fwd';

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  readonly tone?: BadgeTone;
}

const toneClasses: Record<BadgeTone, string> = {
  neutral: 'border-[#f2efe9]/[0.14] bg-[#1b231e]/80 text-[#d0dbd4]',
  emerald: 'border-[#29bf80]/38 bg-[#112a1f] text-[#3fd697]',
  cyan: 'border-[#f2efe9]/[0.16] bg-[#1b231e] text-[#f2efe9]',
  amber: 'border-[#dfa946]/42 bg-[#dfa946]/12 text-[#ebc274]',
  rose: 'border-[#e05263]/42 bg-[#e05263]/14 text-[#f39aa4]',
  gkp: 'border-[#dfa946]/42 bg-[#dfa946]/14 text-[#ebc274]',
  def: 'border-blue-400/32 bg-blue-500/12 text-blue-200',
  mid: 'border-[#29bf80]/38 bg-[#112a1f] text-[#3fd697]',
  fwd: 'border-[#e05263]/42 bg-[#e05263]/14 text-[#f39aa4]',
};

export function Badge({ tone = 'neutral', className, ...props }: BadgeProps) {
  return (
    <span
      data-slot="badge"
      className={cn(
        'inline-flex items-center gap-1.5 rounded-[4px] border px-2 py-0.5 font-mono text-[11px] font-bold tracking-[0.055em] whitespace-nowrap',
        toneClasses[tone],
        className,
      )}
      {...props}
    />
  );
}
