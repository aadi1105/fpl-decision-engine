import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RefreshCw } from 'lucide-react';
import { describe, expect, it, vi } from 'vitest';
import { Button, IconButton } from '@/components/ui/Button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/Dialog';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';

describe('Foundational UI primitives', () => {
  it('renders Button loading state as disabled and aria-busy', () => {
    render(
      <Button variant="primary" loading>
        Applying Transfer
      </Button>,
    );
    const btn = screen.getByRole('button', { name: /Applying Transfer/i });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('aria-busy', 'true');
  });

  it('renders IconButton with accessible label', async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    render(
      <IconButton label="Refresh squad" onClick={onClick}>
        <RefreshCw aria-hidden="true" />
      </IconButton>,
    );

    const btn = screen.getByRole('button', { name: 'Refresh squad' });
    await user.click(btn);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('renders LoadingState and interactive ErrorState retry action', async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();

    render(
      <>
        <LoadingState label="Fetching squad" detail="Connecting to FastAPI" />
        <ErrorState
          title="Connection interrupted"
          message="Could not load /api/v1/user-squad."
          onRetry={onRetry}
          retryLabel="Try Again"
        />
      </>,
    );

    expect(screen.getByRole('status')).toHaveTextContent('Fetching squad');
    expect(screen.getByRole('alert')).toHaveTextContent('Connection interrupted');

    await user.click(screen.getByRole('button', { name: /Try Again/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('opens and closes the accessible Radix Dialog via trigger, close button, and Escape', async () => {
    const user = userEvent.setup();

    render(
      <Dialog>
        <DialogTrigger asChild>
          <Button>Inspect Player</Button>
        </DialogTrigger>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Player Inspector</DialogTitle>
            <DialogDescription>Authoritative FastAPI player details.</DialogDescription>
          </DialogHeader>
          <p>Dialog body content</p>
        </DialogContent>
      </Dialog>,
    );

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Inspect Player' }));
    const dialog = screen.getByRole('dialog');
    expect(dialog).toBeInTheDocument();
    expect(dialog).toHaveTextContent('Player Inspector');
    expect(dialog).toHaveTextContent('Dialog body content');

    await user.click(screen.getByRole('button', { name: 'Close dialog' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Inspect Player' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
