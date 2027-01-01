import * as React from 'react';
import { cn } from '@/lib/cn';

export interface MetricCellProps {
  readonly label: string;
  readonly value: React.ReactNode;
  readonly subtext?: React.ReactNode;
  readonly valueClassName?: string;
  readonly className?: string;
}

/**
 * Terrace Industrial telemetry metric cell.
 * Uses Space Mono strictly for micro technical labels and Space Grotesk bold
 * tabular numerals for high-legibility values (avoiding monospace overload).
 */
export function MetricCell({
  label,
  value,
  subtext,
  valueClassName,
  className,
}: MetricCellProps) {
  return (
    <div data-slot="metric-cell" className={cn('min-w-0', className)}>
      <div className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#92a098]">
        {label}
      </div>
      <div
        className={cn(
          'mt-1 font-body text-[16px] font-extrabold text-[#f2efe9] tabular-nums truncate leading-snug',
          valueClassName,
        )}
      >
        {value}
      </div>
      {subtext && (
        <div className="mt-0.5 font-body text-[12.5px] font-medium text-[#a3b0a8] tabular-nums truncate">
          {subtext}
        </div>
      )}
    </div>
  );
}

export interface SectionHeaderProps {
  readonly title: React.ReactNode;
  readonly icon?: React.ReactNode;
  readonly meta?: React.ReactNode;
  readonly action?: React.ReactNode;
  readonly className?: string;
}

/**
 * Terrace Industrial section header pairing bold Space Grotesk uppercase titles
 * with crisp warm-chalk hairlines and optional editorial/tactical metadata.
 */
export function SectionHeader({
  title,
  icon,
  meta,
  action,
  className,
}: SectionHeaderProps) {
  return (
    <div
      data-slot="section-header"
      className={cn(
        'flex items-center justify-between gap-2 border-b border-[#f2efe9]/[0.09] pb-2.5',
        className,
      )}
    >
      <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <h2 className="inline-flex min-w-0 items-center gap-1.5 font-body text-[15.5px] font-extrabold uppercase tracking-[0.04em] text-[#f2efe9]">
          {icon}
          <span className="truncate">{title}</span>
        </h2>
        {meta && (
          <span className="font-mono text-[11px] font-normal text-[#92a098]">
            {meta}
          </span>
        )}
      </div>
      {action && <div className="flex shrink-0 items-center gap-2">{action}</div>}
    </div>
  );
}
