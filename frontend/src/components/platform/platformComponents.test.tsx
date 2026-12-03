// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../lib/api';
import { PlatformPublicOnly, RequireSuperAdmin } from './platformRoutes';
import { PurgeDialog, ReasonDialog } from './shared';

const useSaMeMock = vi.fn();
vi.mock('../../lib/saHooks', () => ({ useSaMe: () => useSaMeMock() }));

afterEach(() => {
  cleanup();
  useSaMeMock.mockReset();
});

function meState(partial: Record<string, unknown>) {
  return { isPending: false, isError: false, error: null, data: undefined, refetch: vi.fn(), ...partial };
}

function LocationProbe() {
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? '';
  return (
    <div>
      <span data-testid="path">{location.pathname}</span>
      <span data-testid="from">{from}</span>
    </div>
  );
}

function renderGuards(initial: string, state?: unknown) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[{ pathname: initial, state }]}>
        <Routes>
          <Route path="/platform/login" element={<PlatformPublicOnly />}>
            <Route index element={<div>Login form</div>} />
          </Route>
          <Route element={<RequireSuperAdmin />}>
            <Route path="/platform/*" element={<div>Console</div>} />
          </Route>
        </Routes>
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('RequireSuperAdmin', () => {
  it('shows the console to a signed-in admin', () => {
    useSaMeMock.mockReturnValue(meState({ data: { id: 'a', email: 'root@example.com' } }));
    renderGuards('/platform/companies');
    expect(screen.getByText('Console')).toBeTruthy();
  });

  it('shows a spinner (not the console) while the session is loading', () => {
    useSaMeMock.mockReturnValue(meState({ isPending: true }));
    renderGuards('/platform/companies');
    expect(screen.queryByText('Console')).toBeNull();
    expect(screen.getByRole('status')).toBeTruthy();
  });

  it('redirects an unauthenticated visitor to the platform login and remembers where they were going', () => {
    useSaMeMock.mockReturnValue(meState({ isError: true, error: new ApiError(401, 'Not authenticated') }));
    renderGuards('/platform/companies');
    expect(screen.getByText('Login form')).toBeTruthy();
    expect(screen.getByTestId('path').textContent).toBe('/platform/login');
    expect(screen.getByTestId('from').textContent).toBe('/platform/companies');
  });

  it('never renders the console for a 403 (disabled or banned admin) and offers a re-check', async () => {
    const refetch = vi.fn();
    useSaMeMock.mockReturnValue(meState({ isError: true, error: new ApiError(403, 'banned'), refetch }));
    renderGuards('/platform/companies');
    expect(screen.queryByText('Console')).toBeNull();
    expect(screen.getByText('Access denied')).toBeTruthy();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Check again' }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it('shows a retry for server errors instead of the console or a redirect', async () => {
    const refetch = vi.fn();
    useSaMeMock.mockReturnValue(meState({ isError: true, error: new ApiError(500, 'boom'), refetch }));
    renderGuards('/platform/companies');
    expect(screen.queryByText('Console')).toBeNull();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Try again' }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});

describe('PlatformPublicOnly', () => {
  it('shows the login form to a visitor without a session', () => {
    useSaMeMock.mockReturnValue(meState({ isError: true, error: new ApiError(401, 'x') }));
    renderGuards('/platform/login');
    expect(screen.getByText('Login form')).toBeTruthy();
  });

  it('sends an already signed-in admin to the console home', () => {
    useSaMeMock.mockReturnValue(meState({ data: { id: 'a', email: 'root@example.com' } }));
    renderGuards('/platform/login');
    expect(screen.getByText('Console')).toBeTruthy();
    expect(screen.getByTestId('path').textContent).toBe('/platform');
  });

  it('returns to the page the admin was heading to, but only if it is a platform page', () => {
    useSaMeMock.mockReturnValue(meState({ data: { id: 'a', email: 'root@example.com' } }));
    renderGuards('/platform/login', { from: '/platform/users' });
    expect(screen.getByTestId('path').textContent).toBe('/platform/users');
    cleanup();

    renderGuards('/platform/login', { from: 'https://evil.example/steal' });
    expect(screen.getByTestId('path').textContent).toBe('/platform');
  });
});

describe('ReasonDialog', () => {
  function setup(props: Partial<React.ComponentProps<typeof ReasonDialog>> = {}) {
    const onSubmit = vi.fn();
    const onOpenChange = vi.fn();
    render(
      <ReasonDialog
        open
        onOpenChange={onOpenChange}
        title="Suspend company"
        description="Members lose access."
        confirmLabel="Suspend"
        reasonRequired
        onSubmit={onSubmit}
        {...props}
      />,
    );
    return { onSubmit, onOpenChange, user: userEvent.setup() };
  }

  it('keeps the confirm button disabled until a required reason has 3 real characters', async () => {
    const { onSubmit, user } = setup();
    const confirm = screen.getByRole('button', { name: 'Suspend' }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);

    await user.type(screen.getByLabelText(/reason/i), '  a ');
    expect(confirm.disabled).toBe(true);

    await user.clear(screen.getByLabelText(/reason/i));
    await user.type(screen.getByLabelText(/reason/i), 'Non-payment');
    expect(confirm.disabled).toBe(false);

    await user.click(confirm);
    expect(onSubmit).toHaveBeenCalledWith('Non-payment');
  });

  it('trims the reason before submitting it', async () => {
    const { onSubmit, user } = setup();
    await user.type(screen.getByLabelText(/reason/i), '   Fraud review   ');
    await user.click(screen.getByRole('button', { name: 'Suspend' }));
    expect(onSubmit).toHaveBeenCalledWith('Fraud review');
  });

  it('lets an optional-reason action go ahead with no reason', async () => {
    const { onSubmit, user } = setup({ reasonRequired: false, confirmLabel: 'Reactivate' });
    expect(screen.getByLabelText(/reason \(optional\)/i)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: 'Reactivate' }));
    expect(onSubmit).toHaveBeenCalledWith(undefined);
  });

  it('shows a server error inside the dialog and blocks a second submit while loading', async () => {
    const { onSubmit, user } = setup({ error: 'Cannot suspend a company that is suspended', loading: true });
    expect(screen.getByRole('alert').textContent).toContain('Cannot suspend a company that is suspended');
    await user.type(screen.getByLabelText(/reason/i), 'Because');
    await user.keyboard('{Enter}');
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('cancels without submitting', async () => {
    const { onSubmit, onOpenChange, user } = setup();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(onSubmit).not.toHaveBeenCalled();
  });
});

describe('PurgeDialog', () => {
  const SLUG = 'acme-corp';

  function setup(props: Partial<React.ComponentProps<typeof PurgeDialog>> = {}) {
    const onSubmit = vi.fn();
    render(
      <PurgeDialog
        open
        onOpenChange={vi.fn()}
        slug={SLUG}
        purgeEligibleAt="2020-01-01T00:00:00Z"
        onSubmit={onSubmit}
        {...props}
      />,
    );
    const dialog = screen.getByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Delete permanently' }) as HTMLButtonElement;
    return {
      onSubmit,
      confirm,
      user: userEvent.setup(),
      slugInput: within(dialog).getByLabelText(`Type the company slug: ${SLUG}`),
      phraseInput: within(dialog).getByLabelText(`Type: DELETE ${SLUG}`),
      reasonInput: within(dialog).getByLabelText(/reason/i),
    };
  }

  it('stays disabled until the slug, the exact phrase and a reason are all provided', async () => {
    const { confirm, user, slugInput, phraseInput, reasonInput } = setup();
    expect(confirm.disabled).toBe(true);

    await user.type(slugInput, SLUG);
    expect(confirm.disabled).toBe(true);
    await user.type(phraseInput, `DELETE ${SLUG}`);
    expect(confirm.disabled).toBe(true);
    await user.type(reasonInput, 'Retention elapsed');
    expect(confirm.disabled).toBe(false);
  });

  it.each([
    ['wrong slug', 'wrong-slug', 'DELETE acme-corp'],
    ['slug in the wrong case', 'ACME-CORP', 'DELETE acme-corp'],
    ['lowercase verb', 'acme-corp', 'delete acme-corp'],
    ['phrase without the verb', 'acme-corp', 'acme-corp'],
    ['phrase with trailing text', 'acme-corp', 'DELETE acme-corp now'],
  ])('rejects %s', async (_label, slugValue, phraseValue) => {
    const { confirm, user, slugInput, phraseInput, reasonInput } = setup();
    await user.type(slugInput, slugValue);
    await user.type(phraseInput, phraseValue);
    await user.type(reasonInput, 'Retention elapsed');
    expect(confirm.disabled).toBe(true);
  });

  it('submits exactly the confirmation the server checks', async () => {
    const { onSubmit, confirm, user, slugInput, phraseInput, reasonInput } = setup();
    await user.type(slugInput, SLUG);
    await user.type(phraseInput, `DELETE ${SLUG}`);
    await user.type(reasonInput, '  Retention elapsed  ');
    await user.click(confirm);
    expect(onSubmit).toHaveBeenCalledWith({
      confirm_slug: SLUG,
      confirmation_phrase: `DELETE ${SLUG}`,
      reason: 'Retention elapsed',
    });
  });

  it('warns that the server will refuse while the retention window is still open', () => {
    setup({ purgeEligibleAt: '2999-01-01T00:00:00Z' });
    expect(screen.getByText(/retention window ends/i)).toBeTruthy();
  });

  it('does not show the retention warning once the window has elapsed', () => {
    setup();
    expect(screen.queryByText(/retention window/i)).toBeNull();
  });

  it('shows the server refusal inside the dialog', () => {
    setup({ error: 'Company has an active, trialing or past-due paid subscription; cancel it first' });
    expect(screen.getByRole('alert').textContent).toContain('paid subscription');
  });
});
