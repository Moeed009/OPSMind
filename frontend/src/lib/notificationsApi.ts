import { ApiError, api } from './api';

export interface AppNotification {
  id: string;
  tenant_id: string;
  user_id: string;
  department_id: string | null;
  type: string;
  severity: 'info' | 'success' | 'warning' | 'error';
  title: string;
  body: string;
  link_url: string | null;
  is_read: boolean;
  read_at: string | null;
  created_at: string;
}

export interface NotificationListResponse {
  items: AppNotification[];
  unread_count: number;
}

export interface NotificationPreferences {
  approvals: boolean;
  run_failures: boolean;
  connector_alerts: boolean;
  billing: boolean;
  team: boolean;
}

export function fetchNotifications(limit = 25): Promise<NotificationListResponse> {
  return api<NotificationListResponse>(`/notifications?limit=${limit}`);
}

export async function fetchUnreadNotificationCount(): Promise<{ unread_count: number }> {
  try {
    const res = await api<{ unread_count?: number; count?: number }>('/notifications/unread-count');
    return { unread_count: res.unread_count ?? res.count ?? 0 };
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      const fallback = await api<NotificationListResponse>('/notifications?limit=1');
      return { unread_count: fallback.unread_count };
    }
    throw err;
  }
}

export function markNotificationRead(id: string): Promise<AppNotification> {
  return api<AppNotification>(`/notifications/${id}/read`, { method: 'PATCH' });
}

export function markAllNotificationsRead(): Promise<{ updated: number }> {
  return api<{ updated: number }>('/notifications/read-all', { method: 'POST' });
}

export function dismissNotification(id: string): Promise<void> {
  return api<void>(`/notifications/${id}`, { method: 'DELETE' });
}

export function fetchNotificationPreferences(): Promise<NotificationPreferences> {
  return api<NotificationPreferences>('/notifications/preferences');
}

export function updateNotificationPreferences(
  prefs: NotificationPreferences,
): Promise<NotificationPreferences> {
  return api<NotificationPreferences>('/notifications/preferences', {
    method: 'PUT',
    body: { ...prefs },
  });
}
