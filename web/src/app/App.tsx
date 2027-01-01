import { QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';
import { TooltipProvider } from '@/components/ui/Tooltip';
import { createAppQueryClient } from '@/lib/query/queryClient';
import { AppShell } from './AppShell';

export function App() {
  const [queryClient] = useState(() => createAppQueryClient());

  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delayDuration={250}>
        <AppShell />
      </TooltipProvider>
    </QueryClientProvider>
  );
}
