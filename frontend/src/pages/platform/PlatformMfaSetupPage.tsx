import { Check, Copy, ShieldCheck } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { Alert, Button, Input, Spinner } from '../../components/ui';
import { PLATFORM_HOME, PLATFORM_LOGIN } from '../../lib/saApi';
import { useSaLogout, useSaMfaConfirm, useSaMfaSetup } from '../../lib/saHooks';

export default function PlatformMfaSetupPage() {
  const navigate = useNavigate();
  const setup = useSaMfaSetup();
  const confirm = useSaMfaConfirm();
  const logout = useSaLogout();
  const startedRef = useRef(false);

  const [code, setCode] = useState('');
  const [codeError, setCodeError] = useState<string | undefined>();
  const [copiedField, setCopiedField] = useState<'key' | 'uri' | 'codes' | null>(null);
  const [savedCodesConfirmed, setSavedCodesConfirmed] = useState(false);

  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    setup.mutate();
  }, [setup]);

  async function copyText(value: string, field: 'key' | 'uri' | 'codes') {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedField(field);
      setTimeout(() => setCopiedField((prev) => (prev === field ? null : prev)), 2000);
    } catch {
      // Clipboard unavailable in restricted context
    }
  }

  function onConfirm(event: FormEvent) {
    event.preventDefault();
    const cleaned = code.trim().replace(/\s+/g, '');
    if (!/^\d{6}$/.test(cleaned)) {
      setCodeError('Enter the 6-digit code from your authenticator app.');
      return;
    }
    setCodeError(undefined);
    confirm.mutate(cleaned);
  }

  function signOut() {
    logout.mutate(undefined, {
      onSettled: () => navigate(PLATFORM_LOGIN, { replace: true }),
    });
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--bg)] p-4 text-[var(--text)]">
      <div className="w-full max-w-lg rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface)] p-6 shadow-[var(--shadow-sm)]">
        <div className="mb-5 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-[var(--radius-lg)] bg-[var(--warning-soft)] text-[var(--warning)]">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight">Set up multi-factor authentication</h1>
              <p className="text-xs text-[var(--text-muted)]">
                Add this TOTP key to your authenticator app (no QR code).
              </p>
            </div>
          </div>
          <Button variant="ghost" size="sm" onClick={signOut} loading={logout.isPending}>
            Sign out
          </Button>
        </div>

        {confirm.isSuccess ? (
          <div className="space-y-4">
            <Alert kind="success">
              MFA is now enabled. Save these 10 single-use recovery codes now — they will not be shown again.
            </Alert>
            <div className="grid grid-cols-1 gap-2 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg)] p-4 font-mono text-xs sm:grid-cols-2">
              {confirm.data.recovery_codes.map((rc) => (
                <div key={rc} className="select-all">
                  {rc}
                </div>
              ))}
            </div>
            <div className="flex items-center justify-between gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void copyText(confirm.data.recovery_codes.join('\n'), 'codes')}
              >
                {copiedField === 'codes' ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                {copiedField === 'codes' ? 'Copied' : 'Copy all codes'}
              </Button>
            </div>
            <label className="flex items-start gap-2.5 text-sm">
              <input
                type="checkbox"
                className="mt-1"
                checked={savedCodesConfirmed}
                onChange={(e) => setSavedCodesConfirmed(e.target.checked)}
              />
              <span>I saved these recovery codes in a safe place.</span>
            </label>
            <Button
              type="button"
              className="w-full"
              disabled={!savedCodesConfirmed}
              onClick={() => navigate(PLATFORM_HOME, { replace: true })}
            >
              Continue to console
            </Button>
          </div>
        ) : setup.isPending ? (
          <div className="flex items-center justify-center py-10">
            <Spinner className="h-6 w-6 text-[var(--text-muted)]" />
          </div>
        ) : setup.isError ? (
          <div className="space-y-3">
            <Alert kind="error">Could not start MFA setup. {setup.error.message}</Alert>
            <Button type="button" onClick={() => setup.mutate()}>
              Retry setup
            </Button>
          </div>
        ) : setup.data ? (
          <div className="space-y-4">
            <div className="space-y-2 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg)] p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-[var(--text-muted)]">Manual setup key</span>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => void copyText(setup.data.manual_key, 'key')}
                >
                  {copiedField === 'key' ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  {copiedField === 'key' ? 'Copied' : 'Copy key'}
                </Button>
              </div>
              <p className="break-all font-mono text-sm font-semibold select-all">{setup.data.manual_key}</p>
            </div>

            <div className="space-y-2 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg)] p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-[var(--text-muted)]">otpauth:// URI</span>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => void copyText(setup.data.otpauth_uri, 'uri')}
                >
                  {copiedField === 'uri' ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  {copiedField === 'uri' ? 'Copied' : 'Copy URI'}
                </Button>
              </div>
              <p className="break-all font-mono text-xs text-[var(--text-muted)] select-all">
                {setup.data.otpauth_uri}
              </p>
            </div>

            <form noValidate onSubmit={onConfirm} className="space-y-4">
              {confirm.isError && <Alert kind="error">Verification failed. Check the 6-digit code and try again.</Alert>}
              <Input
                label="6-digit code"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                required
                placeholder="123456"
                value={code}
                error={codeError}
                onChange={(e) => setCode(e.target.value)}
              />
              <Button type="submit" className="w-full" loading={confirm.isPending}>
                Enable MFA
              </Button>
            </form>
          </div>
        ) : null}
      </div>
    </div>
  );
}
