import { Moon, ShieldCheck, Sun } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Alert, Button, Input } from '../../components/ui';
import { loginErrorMessage, resolvePlatformRedirect } from '../../lib/saApi';
import { useSaLogin, useSaMfaVerify } from '../../lib/saHooks';
import { useTheme } from '../../lib/themeContext';

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export default function PlatformLoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { theme, toggleTheme } = useTheme();
  const login = useSaLogin();
  const mfaVerify = useSaMfaVerify();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [mfaStep, setMfaStep] = useState(false);
  const [code, setCode] = useState('');
  const [errors, setErrors] = useState<{ email?: string; password?: string; code?: string }>({});

  function onSubmitCredentials(event: FormEvent) {
    event.preventDefault();
    const next: { email?: string; password?: string } = {};
    if (!EMAIL_PATTERN.test(email.trim())) next.email = 'Enter a valid email address.';
    if (!password) next.password = 'Password is required.';
    setErrors(next);
    if (next.email || next.password) return;
    login.mutate(
      { email, password },
      {
        onSuccess: (session) => {
          if (session.mfa_required) {
            setMfaStep(true);
            setCode('');
            return;
          }
          if (session.mfa_enrollment_required) {
            navigate('/platform/mfa-setup', { replace: true });
            return;
          }
          navigate(resolvePlatformRedirect(location.state), { replace: true });
        },
      },
    );
  }

  function onSubmitMfa(event: FormEvent) {
    event.preventDefault();
    const trimmed = code.trim();
    if (trimmed.length < 6) {
      setErrors({ code: 'Enter a 6-digit authenticator code or a recovery code.' });
      return;
    }
    setErrors({});
    mfaVerify.mutate(trimmed, {
      onSuccess: () => navigate(resolvePlatformRedirect(location.state), { replace: true }),
    });
  }

  return (
    <div className="relative flex min-h-screen items-center justify-center bg-[var(--bg)] p-4 text-[var(--text)]">
      <button
        type="button"
        onClick={toggleTheme}
        aria-label="Toggle theme"
        className="absolute right-4 top-4 inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-[var(--text-muted)] hover:text-[var(--text)]"
      >
        {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
      </button>

      <div className="w-full max-w-sm">
        <div className="mb-6 flex flex-col items-center text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-[var(--radius-xl)] bg-[var(--warning-soft)] text-[var(--warning)]">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <h1 className="mt-4 text-xl font-bold tracking-tight">Platform administration</h1>
          <p className="mt-1 text-sm text-[var(--text-muted)]">
            {mfaStep
              ? 'Enter the 6-digit code from your authenticator app or a recovery code.'
              : 'Restricted. Authorised operators only.'}
          </p>
        </div>

        {!mfaStep ? (
          <form
            noValidate
            onSubmit={onSubmitCredentials}
            className="space-y-4 rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface)] p-6 shadow-[var(--shadow-sm)]"
          >
            {login.isError && <Alert kind="error">{loginErrorMessage(login.error)}</Alert>}
            <Input
              label="Email"
              type="email"
              autoComplete="username"
              autoFocus
              required
              value={email}
              error={errors.email}
              onChange={(event) => setEmail(event.target.value)}
            />
            <Input
              label="Password"
              type="password"
              showPasswordToggle
              autoComplete="current-password"
              required
              value={password}
              error={errors.password}
              onChange={(event) => setPassword(event.target.value)}
            />
            <Button type="submit" className="w-full" loading={login.isPending || login.isSuccess}>
              Sign in
            </Button>
          </form>
        ) : (
          <form
            noValidate
            onSubmit={onSubmitMfa}
            className="space-y-4 rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface)] p-6 shadow-[var(--shadow-sm)]"
          >
            {mfaVerify.isError && <Alert kind="error">{loginErrorMessage(mfaVerify.error)}</Alert>}
            <Input
              label="Verification code"
              type="text"
              inputMode="text"
              autoComplete="one-time-code"
              autoFocus
              required
              placeholder="123456 or XXXX-XXXX-XXXX-XXXX"
              value={code}
              error={errors.code}
              onChange={(event) => setCode(event.target.value)}
            />
            <Button type="submit" className="w-full" loading={mfaVerify.isPending || mfaVerify.isSuccess}>
              Verify
            </Button>
            <Button
              type="button"
              variant="ghost"
              className="w-full"
              onClick={() => {
                setMfaStep(false);
                setCode('');
                setErrors({});
                login.reset();
                mfaVerify.reset();
              }}
            >
              Back to sign in
            </Button>
          </form>
        )}
      </div>
    </div>
  );
}
