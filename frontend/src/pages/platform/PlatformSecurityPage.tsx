import { Check, Copy, KeyRound, Monitor, RefreshCw, ShieldCheck } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { Pagination, QueryState, ReasonDialog } from '../../components/platform/shared';
import { Alert, Badge, Button, Card, Input } from '../../components/ui';
import { getErrorMessage } from '../../lib/api';
import { formatDateTime } from '../../lib/saFormat';
import {
  useSaMe,
  useSaRegenerateRecoveryCodes,
  useSaRevokeAllSessions,
  useSaRevokeSession,
  useSaSessions,
} from '../../lib/saHooks';
import type { SuperAdminSessionItem } from '../../lib/saTypes';

export default function PlatformSecurityPage() {
  const navigate = useNavigate();
  const me = useSaMe();
  const regen = useSaRegenerateRecoveryCodes();
  const [sessionsPage, setSessionsPage] = useState(1);
  const sessionsQuery = useSaSessions(sessionsPage);
  const revokeOne = useSaRevokeSession();
  const revokeAll = useSaRevokeAllSessions();

  const [showRegenForm, setShowRegenForm] = useState(false);
  const [totpCode, setTotpCode] = useState('');
  const [codeError, setCodeError] = useState<string | undefined>();
  const [copied, setCopied] = useState(false);
  const [savedConfirmed, setSavedConfirmed] = useState(false);

  const [revokeTarget, setRevokeTarget] = useState<SuperAdminSessionItem | null>(null);
  const [revokeAllOpen, setRevokeAllOpen] = useState(false);

  const admin = me.data;
  const mfaEnabled = Boolean(admin?.mfa_enabled);
  const remaining = admin?.recovery_codes_remaining ?? 0;

  function onRegenerate(event: FormEvent) {
    event.preventDefault();
    const cleaned = totpCode.trim().replace(/\s+/g, '');
    if (!/^\d{6}$/.test(cleaned)) {
      setCodeError('Enter a valid 6-digit authenticator code.');
      return;
    }
    setCodeError(undefined);
    regen.mutate(cleaned, {
      onSuccess: () => {
        setTotpCode('');
        setSavedConfirmed(false);
      },
    });
  }

  async function copyCodes(codes: string[]) {
    try {
      await navigator.clipboard.writeText(codes.join('\n'));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // ignore clipboard errors
    }
  }

  const otherActiveCount = sessionsQuery.data?.other_active_count ?? 0;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold tracking-tight">Account security</h1>
        <p className="mt-1 text-sm text-[var(--text-muted)]">
          Manage TOTP multi-factor authentication, recovery codes, and active Super Admin sessions.
        </p>
      </div>

      <Card className="space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-[var(--radius-lg)] bg-[var(--primary-soft)] text-[var(--primary)]">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-semibold">Authenticator app (TOTP)</h2>
              <p className="text-xs text-[var(--text-muted)]">{admin?.email}</p>
            </div>
          </div>
          <Badge variant={mfaEnabled ? 'success' : 'warning'}>{mfaEnabled ? 'Enabled' : 'Not enrolled'}</Badge>
        </div>

        {!mfaEnabled ? (
          <div className="space-y-3 border-t border-[var(--border)] pt-4">
            <p className="text-sm text-[var(--text-muted)]">
              Protect the platform console with a 6-digit TOTP authenticator app and 10 single-use recovery codes.
            </p>
            <Button type="button" onClick={() => navigate('/platform/mfa-setup')}>
              Set up MFA
            </Button>
          </div>
        ) : (
          <div className="space-y-4 border-t border-[var(--border)] pt-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2 text-sm">
                <KeyRound className="h-4 w-4 text-[var(--text-muted)]" />
                <span>
                  Recovery codes: <strong>{remaining} of 10 remaining</strong>
                </span>
              </div>
              {!showRegenForm && !regen.isSuccess && (
                <Button type="button" variant="outline" size="sm" onClick={() => setShowRegenForm(true)}>
                  <RefreshCw className="h-3.5 w-3.5" />
                  Regenerate recovery codes
                </Button>
              )}
            </div>

            {showRegenForm && !regen.isSuccess && (
              <form
                noValidate
                onSubmit={onRegenerate}
                className="space-y-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg)] p-4"
              >
                <p className="text-xs text-[var(--text-muted)]">
                  Regenerating replaces all unused recovery codes immediately. Enter a current 6-digit authenticator
                  code to confirm.
                </p>
                {regen.isError && <Alert kind="error">Invalid authenticator code. Please try again.</Alert>}
                <Input
                  label="Authenticator code"
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  required
                  placeholder="123456"
                  value={totpCode}
                  error={codeError}
                  onChange={(e) => setTotpCode(e.target.value)}
                />
                <div className="flex items-center gap-2">
                  <Button type="submit" size="sm" loading={regen.isPending}>
                    Confirm regenerate
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setShowRegenForm(false);
                      setTotpCode('');
                      setCodeError(undefined);
                      regen.reset();
                    }}
                  >
                    Cancel
                  </Button>
                </div>
              </form>
            )}

            {regen.isSuccess && (
              <div className="space-y-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg)] p-4">
                <Alert kind="success">
                  New recovery codes generated. Previous codes are now invalid — save these now.
                </Alert>
                <div className="grid grid-cols-1 gap-2 font-mono text-xs sm:grid-cols-2">
                  {regen.data.recovery_codes.map((rc) => (
                    <div key={rc} className="select-all">
                      {rc}
                    </div>
                  ))}
                </div>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => void copyCodes(regen.data.recovery_codes)}
                  >
                    {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                    {copied ? 'Copied' : 'Copy all codes'}
                  </Button>
                  <label className="flex items-center gap-2 text-xs">
                    <input
                      type="checkbox"
                      checked={savedConfirmed}
                      onChange={(e) => setSavedConfirmed(e.target.checked)}
                    />
                    <span>I saved these recovery codes</span>
                  </label>
                  <Button
                    type="button"
                    size="sm"
                    disabled={!savedConfirmed}
                    onClick={() => {
                      setShowRegenForm(false);
                      regen.reset();
                    }}
                  >
                    Done
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}
      </Card>

      <Card className="space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-[var(--radius-lg)] bg-[var(--surface-muted)] text-[var(--text-muted)]">
              <Monitor className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-semibold">Sessions</h2>
              <p className="text-xs text-[var(--text-muted)]">
                Active and recent Super Admin sessions. Refresh tokens rotate on every use.
              </p>
            </div>
          </div>
          {otherActiveCount > 0 && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                revokeAll.reset();
                setRevokeAllOpen(true);
              }}
            >
              Revoke all other sessions
            </Button>
          )}
        </div>

        <QueryState query={sessionsQuery} rows={3}>
          {(data) =>
            data.items.length === 0 ? (
              <p className="text-sm text-[var(--text-muted)]">No recorded sessions found.</p>
            ) : (
              <div className="space-y-2">
                {data.items.map((sess) => {
                  const isRevoked = Boolean(sess.revoked_at);
                  return (
                    <div
                      key={sess.sid}
                      className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg)] p-3.5"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-sm font-medium">
                            {sess.user_agent || 'Unknown client'}
                          </span>
                          {sess.is_current && <Badge variant="success">Current session</Badge>}
                          {sess.mfa && <Badge variant="neutral">MFA</Badge>}
                          {sess.is_enrollment_only && <Badge variant="warning">Enrollment only</Badge>}
                          {isRevoked && <Badge variant="danger">Revoked</Badge>}
                          {!isRevoked && sess.is_expired && <Badge variant="neutral">Expired</Badge>}
                        </div>
                        <p className="text-xs text-[var(--text-muted)]">
                          IP: {sess.ip_address || 'Unknown'} · Created {formatDateTime(sess.created_at)}
                          {sess.last_seen_at ? ` · Last seen ${formatDateTime(sess.last_seen_at)}` : ''}
                          {isRevoked && sess.revoked_reason ? ` · Reason: ${sess.revoked_reason}` : ''}
                        </p>
                      </div>
                      {!isRevoked && !sess.is_expired && !sess.is_current && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => {
                            revokeOne.reset();
                            setRevokeTarget(sess);
                          }}
                        >
                          Revoke
                        </Button>
                      )}
                    </div>
                  );
                })}
                {data.total > data.page_size && (
                  <Pagination
                    page={data.page}
                    pageSize={data.page_size}
                    total={data.total}
                    onPage={setSessionsPage}
                  />
                )}
              </div>
            )
          }
        </QueryState>
      </Card>

      <ReasonDialog
        open={revokeTarget !== null}
        onOpenChange={(open) => {
          if (!open) setRevokeTarget(null);
        }}
        title="Revoke session"
        description={`Immediately revoke session from ${revokeTarget?.ip_address || 'unknown IP'}?`}
        confirmLabel="Revoke session"
        reasonRequired
        loading={revokeOne.isPending}
        error={revokeOne.isError ? getErrorMessage(revokeOne.error) : null}
        onSubmit={(reason) => {
          if (!revokeTarget || !reason) return;
          revokeOne.mutate(
            { sid: revokeTarget.sid, reason },
            { onSuccess: () => setRevokeTarget(null) },
          );
        }}
      />

      <ReasonDialog
        open={revokeAllOpen}
        onOpenChange={setRevokeAllOpen}
        title="Revoke all other sessions"
        description="Immediately sign out every other Super Admin session while keeping your current session active."
        confirmLabel="Confirm revoke all"
        reasonRequired
        loading={revokeAll.isPending}
        error={revokeAll.isError ? getErrorMessage(revokeAll.error) : null}
        onSubmit={(reason) => {
          if (!reason) return;
          revokeAll.mutate(
            { reason, keep_current: true },
            { onSuccess: () => setRevokeAllOpen(false) },
          );
        }}
      />
    </div>
  );
}
