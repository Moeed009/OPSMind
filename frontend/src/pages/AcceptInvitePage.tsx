import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  Building2,
  CheckCircle2,
  LogOut,
  MailWarning,
  Sparkles,
  UserPlus,
} from 'lucide-react';
import {
  Alert,
  AuthLayout,
  Button,
  EmptyState,
  ErrorState,
  Input,
  RoleBadge,
  Skeleton,
} from '../components/kit';
import { api, getErrorMessage } from '../lib/api';
import { useMe } from '../lib/hooks';
import { useInvitationInfo } from '../lib/membersApi';
import { encryptAuthPayload } from '../lib/payloadCrypto';
import { setTenantId } from '../lib/tenant';
import { MIN_PASSWORD_LENGTH, type Me, type Tenant } from '../lib/types';

function matchesMaskedEmail(actualEmail: string, invitedDisplay: string): boolean {
  const actual = actualEmail.trim().toLowerCase();
  const invited = invitedDisplay.trim().toLowerCase();
  if (!actual || !invited) return false;
  if (!invited.includes('***')) return actual === invited;
  const [mLocal, mDomain] = invited.split('@');
  const [aLocal, aDomain] = actual.split('@');
  if (!mDomain || !aDomain || aDomain !== mDomain) return false;
  const prefix = mLocal.replace(/\*\*\*$/, '');
  return !prefix || aLocal.startsWith(prefix);
}

export default function AcceptInvitePage() {
  const [params] = useSearchParams();
  const token = params.get('token');
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: me, isLoading: loadingMe } = useMe();
  const { data: inviteInfo, isLoading: loadingInfo, error: infoError } = useInvitationInfo(token);

  const [password, setPassword] = useState('');
  const [passwordError, setPasswordError] = useState<string | undefined>(undefined);
  const [authError, setAuthError] = useState<string | null>(null);
  const [acceptedTenant, setAcceptedTenant] = useState<Tenant | null>(null);

  const currentEmail = me?.email?.trim().toLowerCase();
  const isLoggedOut = !currentEmail;
  const inviteReturnPath = token ? `/accept-invite?token=${encodeURIComponent(token)}` : '/accept-invite';
  const loginReturnUrl = token
    ? `/login?from=${encodeURIComponent(`/accept-invite?token=${token}`)}`
    : '/login';

  const applyTenantSwitch = async (tenant: Tenant, refreshMeNow = false) => {
    const isTenantQuery = (q: { queryKey: readonly unknown[] }) => q.queryKey[0] !== 'me';
    setAcceptedTenant(tenant);
    setTenantId(tenant.id);
    void queryClient.cancelQueries({ predicate: isTenantQuery });
    queryClient.removeQueries({ type: 'inactive', predicate: isTenantQuery });
    void queryClient.resetQueries({ predicate: isTenantQuery });
    if (refreshMeNow) {
      await queryClient.fetchQuery({
        queryKey: ['me'],
        queryFn: () => api<Me>('/current_user'),
      });
    } else {
      await queryClient.invalidateQueries({ queryKey: ['me'] });
    }
  };

  const accept = useMutation({
    mutationFn: () => api<Tenant>('/invitations/accept', { method: 'POST', body: { token } }),
    onSuccess: (tenant) => applyTenantSwitch(tenant, false),
  });

  const logout = useMutation({
    mutationFn: () => api('/auth/logout', { method: 'POST' }),
    onSettled: () => {
      setTenantId(null);
      queryClient.clear();
      navigate(inviteReturnPath, { replace: true });
    },
  });

  const completeInvite = useMutation({
    mutationFn: async (): Promise<Tenant> => {
      setAuthError(null);
      const encrypted = await encryptAuthPayload({
        token: token ?? '',
        password,
      });
      return api<Tenant>('/invitations/complete', {
        method: 'POST',
        body: { encrypted },
      });
    },
    onSuccess: async (tenant) => {
      setPassword('');
      await applyTenantSwitch(tenant, true);
      navigate('/', { replace: true });
    },
    onError: (err: unknown) => {
      setAuthError(getErrorMessage(err));
    },
  });

  const backLink = isLoggedOut ? (
    <Link to={loginReturnUrl} className="font-medium text-[var(--primary)] hover:underline">
      Back to login
    </Link>
  ) : (
    <Link to="/" className="font-medium text-[var(--primary)] hover:underline">
      Go to dashboard
    </Link>
  );

  if (!token) {
    return (
      <AuthLayout title="Invitation" footer={backLink}>
        <EmptyState
          icon={MailWarning}
          title="Missing invitation token"
          description="This invitation link is incomplete. Please open the full link from your invitation email."
          action={
            <Button variant="secondary" size="sm" onClick={() => navigate('/login')}>
              Back to login
            </Button>
          }
        />
      </AuthLayout>
    );
  }

  if (loadingInfo || loadingMe) {
    return (
      <AuthLayout
        title="Verifying invitation"
        subtitle="Checking invitation details..."
        footer={backLink}
      >
        <div className="space-y-3" aria-label="Loading invitation">
          <Skeleton className="h-20 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      </AuthLayout>
    );
  }

  if (infoError || !inviteInfo || !inviteInfo.is_valid) {
    const message = inviteInfo?.expired
      ? 'This invitation link has expired. Please ask your administrator to send a new invite.'
      : 'This invitation link is invalid, revoked, or has already been accepted.';
    return (
      <AuthLayout title="Invitation unavailable" footer={backLink}>
        <ErrorState title="Invalid or expired invitation" message={message} />
      </AuthLayout>
    );
  }

  if (acceptedTenant) {
    return (
      <AuthLayout
        title={`Welcome to ${acceptedTenant.name}`}
        subtitle="Your workspace membership is now active."
      >
        <div className="space-y-4">
          <Alert kind="success">
            You joined <strong>{acceptedTenant.name}</strong> as{' '}
            <span className="capitalize font-semibold">
              {acceptedTenant.role === 'viewer' ? 'Member' : acceptedTenant.role}
            </span>.
          </Alert>
          <Button className="w-full" onClick={() => navigate('/', { replace: true })}>
            Continue to workspace
          </Button>
        </div>
      </AuthLayout>
    );
  }

  const invitedEmail = inviteInfo.email.trim().toLowerCase();
  const isMatch = Boolean(currentEmail && matchesMaskedEmail(currentEmail, invitedEmail));
  const isMismatch = Boolean(currentEmail && !isMatch);

  return (
    <AuthLayout
      title={`Join ${inviteInfo.tenant_name}`}
      subtitle="You have been invited to collaborate on Coreflow."
      footer={backLink}
    >
      <div className="space-y-4">
        <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface-muted)]/60 p-4 space-y-2.5">
          <div className="flex items-center justify-between text-[13px]">
            <span className="text-[var(--text-muted)]">Company</span>
            <span className="flex items-center gap-1.5 font-semibold text-[var(--text)]">
              <Building2 className="h-3.5 w-3.5 text-[var(--primary)]" />
              {inviteInfo.tenant_name}
            </span>
          </div>

          <div className="flex items-center justify-between text-[13px]">
            <span className="text-[var(--text-muted)]">Assigned Role</span>
            <RoleBadge role={inviteInfo.role} scope="company" />
          </div>

          <div className="flex items-center justify-between text-[13px]">
            <span className="text-[var(--text-muted)]">Invited Email</span>
            <span className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 font-mono text-[11px] text-[var(--text)]">
              {inviteInfo.email}
            </span>
          </div>
        </div>

        {isMismatch && (
          <div className="space-y-3">
            <Alert kind="warning">
              You are signed in as <strong>{me?.email}</strong>, but this invitation was sent to{' '}
              <strong>{inviteInfo.email}</strong>.
            </Alert>
            <Button
              className="w-full"
              variant="primary"
              loading={logout.isPending}
              onClick={() => logout.mutate()}
            >
              <LogOut className="h-4 w-4" />
              Log out &amp; switch to {inviteInfo.email}
            </Button>
          </div>
        )}

        {isMatch && (
          <div className="space-y-3">
            <div className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--success)]/30 bg-[var(--success-soft)] p-2.5 text-[13px] text-[var(--text)]">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--success)]" />
              <span>
                Signed in as <strong>{me?.email}</strong>.
              </span>
            </div>

            {accept.isError && <Alert kind="error">{getErrorMessage(accept.error)}</Alert>}

            <Button className="w-full" loading={accept.isPending} onClick={() => accept.mutate()}>
              <Sparkles className="h-4 w-4" />
              Accept invitation &amp; join
            </Button>
          </div>
        )}

        {isLoggedOut && (
          <div className="space-y-4">
            {authError && <Alert kind="error">{authError}</Alert>}

            <form
              noValidate
              onSubmit={(e) => {
                e.preventDefault();
                setAuthError(null);
                if (!password) {
                  setPasswordError('Password is required.');
                  return;
                }
                if (password.length < MIN_PASSWORD_LENGTH) {
                  setPasswordError(`Password must be at least ${MIN_PASSWORD_LENGTH} characters.`);
                  return;
                }
                setPasswordError(undefined);
                completeInvite.mutate();
              }}
              className="space-y-3"
            >
              <Input
                label="Create Password"
                type="password"
                showPasswordToggle
                autoComplete="new-password"
                required
                hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}
                placeholder="Create a strong password"
                value={password}
                error={passwordError}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (passwordError) setPasswordError(undefined);
                  if (authError) setAuthError(null);
                }}
              />

              <Button
                type="submit"
                className="w-full"
                loading={completeInvite.isPending}
              >
                <UserPlus className="h-4 w-4" />
                Set password &amp; join workspace
              </Button>
            </form>
          </div>
        )}
      </div>
    </AuthLayout>
  );
}
