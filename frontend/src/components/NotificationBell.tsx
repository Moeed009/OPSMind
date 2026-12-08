import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  Bell,
  CheckCheck,
  CheckCircle2,
  Info,
  X,
  XCircle,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { getErrorMessage } from '../lib/api';
import { useActiveTenant } from '../lib/hooks';
import {
  dismissNotification,
  fetchNotifications,
  fetchUnreadNotificationCount,
  markAllNotificationsRead,
  markNotificationRead,
  type AppNotification,
} from '../lib/notificationsApi';
import { timeAgo } from '../lib/runStatus';
import { isSafeInternalPath } from '../lib/safePath';
import { Alert, Skeleton } from './kit';

function SeverityIcon({ severity }: { severity: AppNotification['severity'] }) {
  if (severity === 'success') {
    return <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[var(--success)]" />;
  }
  if (severity === 'warning') {
    return <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--warning)]" />;
  }
  if (severity === 'error') {
    return <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--danger)]" />;
  }
  return <Info className="mt-0.5 h-4 w-4 shrink-0 text-[var(--primary)]" />;
}

export default function NotificationBell() {
  const { active } = useActiveTenant();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);

  const unreadQuery = useQuery({
    queryKey: ['notifications-unread-count', active?.id],
    queryFn: fetchUnreadNotificationCount,
    enabled: Boolean(active?.id),
    refetchInterval: 15_000,
    staleTime: 10_000,
  });

  const polledUnread = unreadQuery.data?.unread_count;

  const listQuery = useQuery({
    queryKey: ['notifications', active?.id],
    queryFn: () => fetchNotifications(25),
    enabled: Boolean(active?.id) && open,
    staleTime: 10_000,
  });

  const prevUnreadRef = useRef<number | undefined>(polledUnread);
  useEffect(() => {
    if (
      polledUnread !== undefined &&
      prevUnreadRef.current !== undefined &&
      polledUnread !== prevUnreadRef.current
    ) {
      void queryClient.invalidateQueries({ queryKey: ['notifications', active?.id] });
    }
    prevUnreadRef.current = polledUnread;
  }, [polledUnread, active?.id, queryClient]);

  const invalidateNotificationQueries = () => {
    void queryClient.invalidateQueries({ queryKey: ['notifications', active?.id] });
    void queryClient.invalidateQueries({ queryKey: ['notifications-unread-count', active?.id] });
  };

  const markReadMut = useMutation({
    mutationFn: markNotificationRead,
    onSuccess: invalidateNotificationQueries,
  });

  const markAllMut = useMutation({
    mutationFn: markAllNotificationsRead,
    onSuccess: invalidateNotificationQueries,
  });

  const dismissMut = useMutation({
    mutationFn: dismissNotification,
    onSuccess: invalidateNotificationQueries,
  });

  const items = listQuery.data?.items ?? [];
  const unreadCount =
    open && listQuery.data !== undefined ? listQuery.data.unread_count : (polledUnread ?? 0);

  const handleOpenItem = (item: AppNotification) => {
    if (!item.is_read) {
      markReadMut.mutate(item.id);
    }
    if (isSafeInternalPath(item.link_url)) {
      navigate(item.link_url);
    }
  };

  return (
    <DropdownMenu.Root open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          aria-label={unreadCount > 0 ? `Notifications, ${unreadCount} unread` : 'Notifications'}
          className="relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--radius-md)] text-[var(--text-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--text)] transition-colors cursor-pointer"
        >
          <Bell className="h-4 w-4" />
          {unreadCount > 0 && (
            <span className="absolute right-0 top-0 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--danger-solid)] px-1 text-[10px] font-semibold tabular-nums text-white ring-2 ring-[var(--bg)]">
              {unreadCount > 99 ? '99+' : unreadCount}
            </span>
          )}
        </button>
      </DropdownMenu.Trigger>

      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={8}
          className="ws-pop z-50 w-[min(24rem,calc(100vw-1.5rem))] overflow-hidden rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface-elevated)] shadow-[var(--shadow-md)]"
        >
          <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-[var(--text)]">Notifications</span>
              {unreadCount > 0 && (
                <span className="rounded-[var(--radius-sm)] bg-[var(--primary-soft)] px-1.5 py-px text-[11px] font-medium text-[var(--primary)]">
                  {unreadCount} new
                </span>
              )}
            </div>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={() => markAllMut.mutate()}
                disabled={markAllMut.isPending}
                className="inline-flex items-center gap-1.5 rounded text-[13px] font-medium text-[var(--text-muted)] hover:text-[var(--text)] cursor-pointer disabled:opacity-50"
              >
                <CheckCheck className="h-3.5 w-3.5" />
                Mark all read
              </button>
            )}
          </div>

          <div className="max-h-[26rem] divide-y divide-[var(--border)] overflow-y-auto">
            {listQuery.isPending ? (
              <div className="space-y-2.5 p-3.5" role="status" aria-label="Loading notifications">
                <Skeleton className="h-12 w-full" />
                <Skeleton className="h-12 w-full" />
              </div>
            ) : listQuery.isError ? (
              <div className="p-4">
                <Alert kind="error">{getErrorMessage(listQuery.error)}</Alert>
              </div>
            ) : items.length === 0 ? (
              <div className="px-4 py-8 text-center">
                <Bell className="mx-auto mb-2 h-6 w-6 text-[var(--text-subtle)] opacity-60" />
                <p className="text-sm font-medium text-[var(--text)]">All caught up</p>
                <p className="mt-1 text-[13px] text-[var(--text-muted)]">
                  Approvals, workflow alerts, and billing updates will appear here.
                </p>
              </div>
            ) : (
              items.map((item) => (
                <div
                  key={item.id}
                  className={`group flex items-start gap-3 px-4 py-3 transition-colors hover:bg-[var(--surface-muted)] ${
                    !item.is_read ? 'bg-[var(--primary-soft)]/50' : ''
                  }`}
                >
                  <SeverityIcon severity={item.severity} />
                  <DropdownMenu.Item
                    onSelect={() => handleOpenItem(item)}
                    className="min-w-0 flex-1 cursor-pointer rounded outline-none data-[highlighted]:ring-2 data-[highlighted]:ring-[var(--primary-glow)]"
                  >
                    <div className="flex items-center gap-1.5">
                      <p className="truncate text-[13px] font-medium text-[var(--text)]">
                        {item.title}
                      </p>
                      {!item.is_read && (
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--primary)]" />
                      )}
                    </div>
                    {item.body && (
                      <p className="mt-0.5 line-clamp-2 text-[13px] leading-snug text-[var(--text-muted)]">
                        {item.body}
                      </p>
                    )}
                    <p className="mt-1 text-xs text-[var(--text-subtle)]">
                      {timeAgo(item.created_at)}
                    </p>
                  </DropdownMenu.Item>
                  <button
                    type="button"
                    aria-label="Dismiss notification"
                    onClick={(e) => {
                      e.stopPropagation();
                      dismissMut.mutate(item.id);
                    }}
                    className="rounded p-1 text-[var(--text-subtle)] opacity-100 sm:opacity-0 transition-opacity hover:bg-[var(--surface)] hover:text-[var(--text)] sm:group-hover:opacity-100 focus:opacity-100 cursor-pointer"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))
            )}
          </div>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
