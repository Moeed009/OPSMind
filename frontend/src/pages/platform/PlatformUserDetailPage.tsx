import { ArrowLeft, LogOut, UserCheck, UserX } from 'lucide-react';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { QueryState, ReasonDialog, SectionCard, StatusBadge } from '../../components/platform/shared';
import {
  Alert,
  Button,
  EmptyState,
  PageHeader,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  useToast,
} from '../../components/ui';
import { getErrorMessage } from '../../lib/api';
import { formatDateTime, humanize } from '../../lib/saFormat';
import { useUser, useUserAction } from '../../lib/saHooks';
import type { PlatformUser, UserAction } from '../../lib/saTypes';

interface UserActionCopy {
  title: string;
  description: string;
  confirm: string;
  done: string;
  variant: 'danger' | 'primary';
}

const USER_ACTION_COPY: Record<UserAction, UserActionCopy> = {
  disable: {
    title: 'Disable user',
    description:
      'The account is blocked in the identity provider and signed out everywhere. It cannot log in again until it is enabled.',
    confirm: 'Disable user',
    done: 'User disabled',
    variant: 'danger',
  },
  enable: {
    title: 'Enable user',
    description: 'The account can log in again. Earlier sessions stay ended.',
    confirm: 'Enable user',
    done: 'User enabled',
    variant: 'primary',
  },
  'revoke-sessions': {
    title: 'Sign user out everywhere',
    description: 'Every existing session and refresh token stops working. The user can sign in again with their password.',
    confirm: 'Sign out everywhere',
    done: 'Sessions revoked',
    variant: 'danger',
  },
};

function UserBody({ user }: { user: PlatformUser }) {
  const { toast } = useToast();
  const action = useUserAction(user.id);
  const [dialog, setDialog] = useState<UserAction | null>(null);

  function open(kind: UserAction) {
    action.reset();
    setDialog(kind);
  }

  const copy = dialog ? USER_ACTION_COPY[dialog] : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title={user.full_name || user.email}
        description={user.full_name ? user.email : undefined}
        badge={<StatusBadge value={user.is_active ? 'active' : 'disabled'} />}
        actions={
          <>
            {user.is_active ? (
              <Button variant="danger" size="sm" onClick={() => open('disable')}>
                <UserX className="h-3.5 w-3.5" />
                Disable
              </Button>
            ) : (
              <Button variant="primary" size="sm" onClick={() => open('enable')}>
                <UserCheck className="h-3.5 w-3.5" />
                Enable
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={() => open('revoke-sessions')}>
              <LogOut className="h-3.5 w-3.5" />
              Sign out everywhere
            </Button>
          </>
        }
      />

      {!user.is_active && <Alert kind="warning">This account is disabled and cannot sign in.</Alert>}

      <SectionCard title="Account">
        <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
          <div>
            <dt className="text-xs text-[var(--text-muted)]">Created</dt>
            <dd className="mt-0.5 text-sm">{formatDateTime(user.created_at)}</dd>
          </div>
          <div>
            <dt className="text-xs text-[var(--text-muted)]">Sessions last revoked</dt>
            <dd className="mt-0.5 text-sm">{formatDateTime(user.sessions_revoked_at)}</dd>
          </div>
        </dl>
      </SectionCard>

      <SectionCard title="Company memberships">
        {user.memberships.length === 0 ? (
          <EmptyState title="No memberships" description="This user does not belong to any company." />
        ) : (
          <Table aria-label="Memberships">
            <TableHeader>
              <TableRow>
                <TableHead>Company</TableHead>
                <TableHead>Role</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {user.memberships.map((m) => (
                <TableRow key={m.tenant_id}>
                  <TableCell>
                    <Link
                      to={`/platform/companies/${m.tenant_id}`}
                      className="font-medium hover:text-[var(--primary)] hover:underline"
                    >
                      {m.tenant_name}
                    </Link>
                    <div className="font-mono text-xs text-[var(--text-subtle)]">{m.tenant_slug}</div>
                  </TableCell>
                  <TableCell>{humanize(m.role)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </SectionCard>

      {copy && dialog && (
        <ReasonDialog
          open
          onOpenChange={(next) => !next && setDialog(null)}
          title={copy.title}
          description={copy.description}
          confirmLabel={copy.confirm}
          variant={copy.variant}
          reasonRequired={false}
          loading={action.isPending}
          error={action.isError ? getErrorMessage(action.error) : null}
          onSubmit={(reason) =>
            action.mutate(
              { action: dialog, reason },
              {
                onSuccess: () => {
                  setDialog(null);
                  toast({ title: copy.done, variant: 'success' });
                },
              },
            )
          }
        />
      )}
    </div>
  );
}

export default function PlatformUserDetailPage() {
  const { id } = useParams<{ id: string }>();
  const user = useUser(id);

  return (
    <div className="space-y-4">
      <Link
        to="/platform/users"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-muted)] hover:text-[var(--text)]"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Users
      </Link>
      <QueryState query={user} rows={5}>
        {(data) => <UserBody user={data} />}
      </QueryState>
    </div>
  );
}
