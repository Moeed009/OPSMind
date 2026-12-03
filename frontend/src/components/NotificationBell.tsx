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
import { useActiveTenant } from '../lib/hooks';
import {
  dismissNotification,
  fetchNotifications,
  fetchUnreadNotificationCount,
  markAllNotificationsRead,
  markNotificationRead,
  type AppNotification,
} from '../lib/notificationsApi';
import { Skeleton } from './ui';

function timeAgo(iso: string): string {
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return 'Just now';
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
}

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
    if (item.link_url) {
      navigate(item.link_url);
    }
  };

  return (
    <DropdownMenu.Root open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          aria-label="Notifications"
          className="relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-[var(--text-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--text)] transition-colors cursor-pointer"
        >
          <Bell className="h-4 w-4" />
          {unreadCount > 0 && (
            <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] font-bold text-white shadow-sm">
              {unreadCount > 99 ? '99+' : unreadCount}
            </span>
          )}
        </button>
      </DropdownMenu.Trigger>

      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={6}
          className="z-50 w-80 sm:w-96 overflow-hidden rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] shadow-[var(--shadow-md)]"
        >
          <div className="flex items-center justify-between border-b border-[var(--border)] px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-[var(--text)]">Notifications</span>
              {unreadCount > 0 && (
                <span className="rounded-full bg-[var(--primary-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--primary)]">
                  {unreadCount} new
                </span>
              )}
            </div>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={() => markAllMut.mutate()}
                disabled={markAllMut.isPending}
                className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--primary)] hover:underline cursor-pointer disabled:opacity-50"
              >
                <CheckCheck className="h-3.5 w-3.5" />
                Mark all read
              </button>
            )}
          </div>

          <div className="max-h-96 overflow-y-auto divide-y divide-[var(--border)]">
            {listQuery.isPending ? (
              <div className="space-y-2.5 p-3.5" role="status" aria-label="Loading notifications">
                <Skeleton className="h-12 w-full" />
                <Skeleton className="h-12 w-full" />
              </div>
            ) : items.length === 0 ? (
              <div className="px-4 py-8 text-center">
                <Bell className="mx-auto mb-2 h-6 w-6 text-[var(--text-subtle)] opacity-60" />
                <p className="text-xs font-medium text-[var(--text)]">All caught up</p>
                <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  Approvals, workflow alerts, and billing updates will appear here.
                </p>
              </div>
            ) : (
              items.map((item) => (
                <div
                  key={item.id}
                  className={`group flex items-start gap-2.5 px-3.5 py-2.5 transition-colors hover:bg-[var(--surface-muted)] ${
                    !item.is_read ? 'bg-[var(--primary)]/5' : ''
                  }`}
                >
                  <SeverityIcon severity={item.severity} />
                  <DropdownMenu.Item
                    onSelect={() => handleOpenItem(item)}
                    className="min-w-0 flex-1 cursor-pointer focus:outline-none"
                  >
                    <div className="flex items-center gap-1.5">
                      <p className="truncate text-xs font-semibold text-[var(--text)]">
                        {item.title}
                      </p>
                      {!item.is_read && (
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--primary)]" />
                      )}
                    </div>
                    {item.body && (
                      <p className="mt-0.5 line-clamp-2 text-[11px] text-[var(--text-muted)]">
                        {item.body}
                      </p>
                    )}
                    <p className="mt-1 text-[10px] text-[var(--text-subtle)]">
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
