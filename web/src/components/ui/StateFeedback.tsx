import * as React from 'react';
import { AlertTriangle, Inbox, Loader2, RefreshCw } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Button } from './Button';

export interface LoadingStateProps {
  readonly label?: string;
  readonly detail?: string;
  readonly compact?: boolean;
  readonly className?: string;
}

export function LoadingState({
  label = 'Loading data…',
  detail,
  compact = false,
  className,
}: LoadingStateProps) {
  return (
    <div
      role="status"
      aria-live="polite"
      className={cn(
        'flex flex-col items-center justify-center rounded-[10px] border border-[#f2efe9]/[0.1] bg-[#131715]/95 text-center',
        compact ? 'px-4 py-5 gap-2' : 'px-6 py-10 gap-3',
        className,
      )}
    >
      <Loader2 className="h-5 w-5 animate-spin text-[#29bf80]" aria-hidden="true" />
      <div className="space-y-0.5">
        <p className="font-body text-[14px] font-bold text-[#f2efe9]">{label}</p>
        {detail && (
          <p className="font-body text-[12.5px] text-[#9aa79f]">{detail}</p>
        )}
      </div>
    </div>
  );
}

export interface ErrorStateProps {
  readonly title?: string;
  readonly message: string;
  readonly onRetry?: () => void;
  readonly retryLabel?: string;
  readonly compact?: boolean;
  readonly className?: string;
}

export function ErrorState({
  title = 'Unable to load data',
  message,
  onRetry,
  retryLabel = 'Retry',
  compact = false,
  className,
}: ErrorStateProps) {
  return (
    <div
      role="alert"
      className={cn(
        'flex flex-col items-center justify-center rounded-[10px] border border-[#e05263]/38 bg-[#1a1113] text-center',
        compact ? 'px-4 py-5 gap-2.5' : 'px-6 py-8 gap-3',
        className,
      )}
    >
      <div className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-[#e05263]/16 text-[#f39aa4]">
        <AlertTriangle className="h-4 w-4" aria-hidden="true" />
      </div>
      <div className="max-w-md space-y-1">
        <p className="font-body text-[14px] font-extrabold text-[#f2efe9]">{title}</p>
        <p className="font-body text-[12.5px] text-[#d6ded9] leading-relaxed">
          {message}
        </p>
      </div>
      {onRetry && (
        <Button variant="secondary" size="sm" onClick={onRetry}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          {retryLabel}
        </Button>
      )}
    </div>
  );
}

export interface EmptyStateProps {
  readonly title: string;
  readonly description?: string;
  readonly action?: React.ReactNode;
  readonly compact?: boolean;
  readonly className?: string;
}

export function EmptyState({
  title,
  description,
  action,
  compact = false,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center rounded-[10px] border border-dashed border-[#f2efe9]/[0.14] bg-[#0e1310]/90 text-center',
        compact ? 'px-4 py-6 gap-2' : 'px-6 py-10 gap-3',
        className,
      )}
    >
      <div className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-[#f2efe9]/[0.06] text-[#9aa79f]">
        <Inbox className="h-4 w-4" aria-hidden="true" />
      </div>
      <div className="max-w-md space-y-1">
        <p className="font-body text-[14px] font-extrabold text-[#f2efe9]">{title}</p>
        {description && (
          <p className="font-body text-[12.5px] text-[#9aa79f] leading-relaxed">
            {description}
          </p>
        )}
      </div>
      {action && <div className="pt-1">{action}</div>}
    </div>
  );
}
