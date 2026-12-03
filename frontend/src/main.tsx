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
  defaultOptions: { queries: { refetchOnWindowFocus: false } },
  // F4-05: any query failing with 401 (session expired and refresh failed) re-checks the matching
  // session (tenant 'me' or platform 'sa/me'), so the app routes back to the right login page.
  queryCache: new QueryCache({
    onError: (error, query) => {
      const key = sessionKeyAfterUnauthorized(error, query.queryKey);
      if (key) void queryClient.invalidateQueries({ queryKey: key });
    },
  }),
});

// F4-01: a tenant switch (in this tab or another) must never show the previous tenant's cached data.
subscribeTenant(() => {
  void queryClient.resetQueries({ predicate: (query) => query.queryKey[0] !== 'me' });
  // The account itself is not tenant data: refresh it without blanking the whole app.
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
