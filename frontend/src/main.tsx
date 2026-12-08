import { QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import SurfaceScope from './components/SurfaceScope';
import { ToastProvider, TooltipProvider } from './components/ui';
import { sessionKeyAfterUnauthorized } from './lib/queryErrors';
import { subscribeTenant } from './lib/tenant';
import { ThemeProvider } from './lib/theme';
import './index.css';
import './styles/workspace.css';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      gcTime: 5 * 60_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
  queryCache: new QueryCache({
    onError: (error, query) => {
      const key = sessionKeyAfterUnauthorized(error, query.queryKey);
      if (key) void queryClient.invalidateQueries({ queryKey: key });
    },
  }),
});

subscribeTenant(() => {
  void queryClient.resetQueries({ predicate: (query) => query.queryKey[0] !== 'me' });
  void queryClient.invalidateQueries({ queryKey: ['me'] });
});

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider>
      <TooltipProvider>
        <ToastProvider>
          <QueryClientProvider client={queryClient}>
            <BrowserRouter>
              <SurfaceScope />
              <App />
            </BrowserRouter>
          </QueryClientProvider>
        </ToastProvider>
      </TooltipProvider>
    </ThemeProvider>
  </StrictMode>,
);
