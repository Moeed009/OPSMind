import type { ReactNode } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { ApiError } from '../../lib/api';
import { PLATFORM_LOGIN, resolvePlatformRedirect } from '../../lib/saApi';
import { useSaMe } from '../../lib/saHooks';
import { Button, Spinner } from '../ui';

export function PlatformSpinner() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--bg)]">
      <Spinner className="h-6 w-6 text-[var(--text-muted)]" />
    </div>
  );
}

function PlatformMessage({ title, message, action }: { title: string; message: string; action?: ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-[var(--bg)] p-6 text-center text-[var(--text)]">
      <h1 className="text-base font-semibold">{title}</h1>
      <p className="max-w-sm text-sm text-[var(--text-muted)]">{message}</p>
      {action}
    </div>
  );
}

/** Everything under /platform except the login page requires a valid Super Admin session. */
export function RequireSuperAdmin() {
  const location = useLocation();
  const me = useSaMe();

  if (me.isPending) return <PlatformSpinner />;
  if (me.error instanceof ApiError && me.error.status === 401) {
    return <Navigate to={PLATFORM_LOGIN} replace state={{ from: location.pathname + location.search }} />;
  }
  if (me.error instanceof ApiError && me.error.status === 403) {
    return (
      <PlatformMessage
        title="Access denied"
        message="This account cannot use the platform console right now."
        action={
          <Button variant="secondary" onClick={() => void me.refetch()}>
            Check again
          </Button>
        }
      />
    );
  }
  if (me.isError) {
    return (
      <PlatformMessage
        title="Could not load your session"
        message="The platform API did not respond. Check the connection and try again."
        action={<Button onClick={() => void me.refetch()}>Try again</Button>}
      />
    );
  }
  if (me.data?.mfa_enrollment_required && location.pathname !== '/platform/mfa-setup') {
    return <Navigate to="/platform/mfa-setup" replace />;
  }
  return <Outlet />;
}

/** The login page: an already signed-in admin is sent straight to the console. */
export function PlatformPublicOnly() {
  const location = useLocation();
  const me = useSaMe();

  if (me.isPending) return <PlatformSpinner />;
  if (me.data) return <Navigate to={resolvePlatformRedirect(location.state)} replace />;
  return <Outlet />;
}
