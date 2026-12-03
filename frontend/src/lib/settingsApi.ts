import { api } from './api';
import type { Tenant } from './types';

export interface EmailSetting {
  id?: string | null;
  tenant_id?: string;
  provider?: string;
  smtp_host: string | null;
  smtp_port: number;
  smtp_username: string | null;
  has_password: boolean;
  from_email: string;
  from_name: string;
  use_tls: boolean;
  use_ssl: boolean;
  is_active: boolean;
  configured?: boolean;
  using_system_default?: boolean;
}

export interface EmailSettingUpdatePayload {
  provider?: string;
  smtp_host: string | null;
  smtp_port: number;
  smtp_username: string | null;
  smtp_password?: string | null;
  from_email: string;
  from_name: string;
  use_tls: boolean;
  use_ssl: boolean;
  is_active: boolean;
}

export interface TestEmailResponse {
  success: boolean;
  message: string;
}

export function updateCurrentTenant(name: string): Promise<Tenant> {
  return api<Tenant>('/tenant', {
    method: 'PATCH',
    body: { name },
  });
}

export function getEmailSettings(): Promise<EmailSetting> {
  return api<EmailSetting>('/settings/email');
}

export function updateEmailSettings(payload: EmailSettingUpdatePayload): Promise<EmailSetting> {
  return api<EmailSetting>('/settings/email', {
    method: 'PUT',
    body: { ...payload },
  });
}

export function sendTestEmail(recipientEmail: string): Promise<TestEmailResponse> {
  return api<TestEmailResponse>('/settings/email/test', {
    method: 'POST',
    body: { recipient_email: recipientEmail },
  });
}
