import * as React from 'react';
import { ErrorState } from './StateFeedback';

export interface ErrorBoundaryProps {
  readonly children: React.ReactNode;
  readonly fallbackTitle?: string;
  readonly resetKey?: string | number;
}

interface ErrorBoundaryState {
  readonly error: Error | null;
}

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  override state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  override componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (prevProps.resetKey !== this.props.resetKey && this.state.error !== null) {
      this.setState({ error: null });
    }
  }

  private readonly handleReset = () => {
    this.setState({ error: null });
  };

  override render(): React.ReactNode {
    if (this.state.error) {
      return (
        <div className="mx-auto max-w-2xl px-4 py-10">
          <ErrorState
            title={this.props.fallbackTitle ?? 'Something went wrong loading this view'}
            message={this.state.error.message || 'An unexpected rendering error occurred.'}
            onRetry={this.handleReset}
            retryLabel="Reload View"
          />
        </div>
      );
    }

    return this.props.children;
  }
}
