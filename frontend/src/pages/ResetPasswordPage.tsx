import { useMutation } from '@tanstack/react-query';
import { useEffect, useState, type FormEvent } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Alert, AuthLayout, Button, ErrorState, Input } from '../components/kit';
import { api, getErrorMessage } from '../lib/api';
import { encryptAuthPayload } from '../lib/payloadCrypto';
import { MIN_PASSWORD_LENGTH, type MessageResult } from '../lib/types';

interface RecoveryParams {
  tokenHash: string | null;
  accessToken: string | null;
  linkError: string | null;
}

function readRecoveryParams(search: string, hash: string): RecoveryParams {
  const effectiveSearch = search || window.location.search;
  const effectiveHash = hash || window.location.hash;

  const searchParams = new URLSearchParams(effectiveSearch);
  const hashParams = new URLSearchParams(effectiveHash.replace(/^#/, ''));

  const searchType = searchParams.get('type');
  const hashType = hashParams.get('type');

  const rawTokenHash = searchParams.get('token_hash');
  const tokenHash =
    rawTokenHash && (!searchType || searchType === 'recovery') ? rawTokenHash : null;

  const rawAccessToken = hashParams.get('access_token');
  const accessToken =
    rawAccessToken && (!hashType || hashType === 'recovery') ? rawAccessToken : null;

  const linkError =
    searchParams.get('error_description') ?? hashParams.get('error_description') ?? null;

  return { tokenHash, accessToken, linkError };
}

export default function ResetPasswordPage() {
  const location = useLocation();
  const [{ tokenHash, accessToken, linkError }] = useState(() =>
    readRecoveryParams(location.search, location.hash),
  );
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [fieldErrors, setFieldErrors] = useState<{ password?: string; confirm?: string }>({});

  useEffect(() => {
    if (window.location.hash || window.location.search) {
      window.history.replaceState(null, '', window.location.pathname);
    }
  }, []);

  const reset = useMutation({
    mutationFn: async () => {
      const payload = tokenHash
        ? { token_hash: tokenHash, new_password: password }
        : { access_token: accessToken, new_password: password };
      const encrypted = await encryptAuthPayload(payload);
      return api<MessageResult>('/auth/password/reset', {
        method: 'POST',
        body: { encrypted },
      });
    },
    onSuccess: () => {
      setPassword('');
      setConfirm('');
      setFieldErrors({});
    },
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (reset.isError || reset.isSuccess) {
      reset.reset();
    }
    const errors: { password?: string; confirm?: string } = {};
    if (password.length < MIN_PASSWORD_LENGTH) {
      errors.password = `Password must be at least ${MIN_PASSWORD_LENGTH} characters.`;
    }
    if (password !== confirm) {
      errors.confirm = 'Passwords do not match.';
    }
    if (errors.password || errors.confirm) {
      setFieldErrors(errors);
      return;
    }
    setFieldErrors({});
    reset.mutate();
  }

  const loginLink = (
    <Link to="/login" className="font-medium text-[var(--primary)] hover:underline">
      Back to log in
    </Link>
  );

  if ((!tokenHash && !accessToken) || linkError) {
    return (
      <AuthLayout title="Reset link problem" footer={loginLink}>
        <ErrorState
          title="Invalid or expired reset link"
          message={linkError ?? 'This reset link is invalid or has expired.'}
        />
        <p className="text-center text-[13px] text-[var(--text-muted)]">
          <Link to="/forgot-password" className="font-medium text-[var(--primary)] hover:underline">
            Request a new link
          </Link>
        </p>
      </AuthLayout>
    );
  }

  if (reset.isSuccess) {
    return (
      <AuthLayout title="Password updated" footer={loginLink}>
        <Alert kind="success">{reset.data.message}</Alert>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Choose a new password" footer={loginLink}>
      <form noValidate onSubmit={onSubmit} className="space-y-4">
        {reset.isError && (
          <Alert kind="error" onClose={() => reset.reset()}>
            {getErrorMessage(reset.error)}
          </Alert>
        )}
        <Input
          label="New password"
          type="password"
          showPasswordToggle
          autoComplete="new-password"
          required
          hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}
          value={password}
          error={fieldErrors.password}
          onChange={(event) => {
            setPassword(event.target.value);
            if (fieldErrors.password) setFieldErrors((prev) => ({ ...prev, password: undefined }));
            if (reset.isError) reset.reset();
          }}
        />
        <Input
          label="Confirm new password"
          type="password"
          showPasswordToggle
          autoComplete="new-password"
          required
          value={confirm}
          error={fieldErrors.confirm}
          onChange={(event) => {
            setConfirm(event.target.value);
            if (fieldErrors.confirm) setFieldErrors((prev) => ({ ...prev, confirm: undefined }));
            if (reset.isError) reset.reset();
          }}
        />
        <Button type="submit" size="lg" className="w-full" loading={reset.isPending}>
          Update password
        </Button>
      </form>
    </AuthLayout>
  );
}
