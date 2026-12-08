// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '../lib/theme';
import { ToastProvider, TooltipProvider } from '../components/ui';
import SettingsPage from './SettingsPage';

const mockUseActiveTenant = vi.fn();

vi.mock('../lib/hooks', () => ({
  useActiveTenant: () => mockUseActiveTenant(),
  useMe: () => ({ data: { id: 'u-1', email: 'op@acme.com', tenants: [] } }),
}));

vi.mock('../lib/deptWorkflowsApi', () => ({
  useAllWorkflowTemplates: () => ({ data: [] }),
}));

vi.mock('../lib/departmentsApi', () => ({
  useDepartments: () => ({ data: [] }),
}));

function renderWithProviders(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <ThemeProvider>
      <TooltipProvider>
        <ToastProvider>
          <QueryClientProvider client={qc}>
            <MemoryRouter>{ui}</MemoryRouter>
          </QueryClientProvider>
        </ToastProvider>
      </TooltipProvider>
    </ThemeProvider>,
  );
}

describe('Phase 4 Pages', () => {
  afterEach(() => {
    cleanup();
  });

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('enforces owner/admin role gating on SettingsPage', () => {
    mockUseActiveTenant.mockReturnValue({ active: { id: 't-1', name: 'Acme', role: 'builder' } });
    renderWithProviders(<SettingsPage />);
    expect(screen.getByText('Admin Access Required')).toBeTruthy();
    cleanup();

    mockUseActiveTenant.mockReturnValue({ active: { id: 't-1', name: 'Acme', role: 'admin' } });
    renderWithProviders(<SettingsPage />);
    expect(screen.getByText('Workspace Settings')).toBeTruthy();
    expect(screen.getByText('Notification Preferences')).toBeTruthy();
  });
});
