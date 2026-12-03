import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { encryptAuthPayload } from './payloadCrypto';
import { saApi, toQuery } from './saApi';
import type {
  AiUsage,
  CompanyAction,
  CompanyDepartment,
  CompanyDetail,
  CompanyMember,
  CompanySummary,
  Integrations,
  LifecycleResult,
  MfaConfirmOut,
  MfaRecoveryCodesOut,
  MfaSetupOut,
  Overview,
  Paginated,
  PlatformUser,
  PurgeInput,
  PurgeResult,
  RevokeAllSessionsOut,
  SaAdmin,
  SaSession,
  SecurityLog,
  SuperAdminSessionItem,
  SuperAdminSessionList,
  SystemHealth,
  UserAction,
  WorkflowsMonitoring,
} from './saTypes';

/** Every platform query/mutation lives under the 'sa' key prefix, separate from the tenant app. */
export const saKeys = {
  all: ['sa'] as const,
  me: ['sa', 'me'] as const,
  sessions: ['sa', 'sessions'] as const,
  companies: ['sa', 'companies'] as const,
  company: (id: string) => ['sa', 'company', id] as const,
  users: ['sa', 'users'] as const,
  user: (id: string) => ['sa', 'user', id] as const,
  overview: ['sa', 'overview'] as const,
};

// ------------------------------------------------------------------ session

export function useSaMe() {
  return useQuery({
    queryKey: saKeys.me,
    queryFn: () => saApi<SaAdmin>('/auth/me'),
    retry: false,
    staleTime: 60_000,
  });
}

export function useSaLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (input: { email: string; password: string }) => {
      // Same RSA+AES envelope as the tenant login; production rejects plaintext credentials.
      const encrypted = await encryptAuthPayload({ email: input.email.trim(), password: input.password });
      return saApi<SaSession>('/auth/login', { method: 'POST', body: { encrypted } });
    },
    onSuccess: (session) => {
      if (session.admin) {
        qc.setQueryData(saKeys.me, session.admin);
      }
    },
  });
}

export function useSaMfaVerify() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (code: string) =>
      saApi<SaSession>('/auth/mfa/verify', { method: 'POST', body: { code: code.trim() } }),
    onSuccess: (session) => {
      if (session.admin) {
        qc.setQueryData(saKeys.me, session.admin);
      }
    },
  });
}

export function useSaMfaSetup() {
  return useMutation({
    mutationFn: () => saApi<MfaSetupOut>('/auth/mfa/setup', { method: 'POST' }),
  });
}

export function useSaMfaConfirm() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (code: string) =>
      saApi<MfaConfirmOut>('/auth/mfa/confirm', { method: 'POST', body: { code: code.trim() } }),
    onSuccess: (data) => {
      qc.setQueryData(saKeys.me, data.admin);
    },
  });
}

export function useSaRegenerateRecoveryCodes() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (code: string) =>
      saApi<MfaRecoveryCodesOut>('/auth/mfa/recovery-codes/regenerate', {
        method: 'POST',
        body: { code: code.trim() },
      }),
    onSuccess: (data) => {
      qc.setQueryData<SaAdmin | undefined>(saKeys.me, (prev) =>
        prev ? { ...prev, recovery_codes_remaining: data.recovery_codes_remaining } : prev,
      );
    },
  });
}

export function useSaSessions(page: number) {
  return useQuery({
    queryKey: [...saKeys.sessions, page],
    queryFn: () =>
      saApi<SuperAdminSessionList>(`/auth/sessions${toQuery({ page, page_size: 25 })}`),
    placeholderData: keepPreviousData,
  });
}

export function useSaRevokeSession() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ sid, reason }: { sid: string; reason: string }) =>
      saApi<SuperAdminSessionItem>(`/auth/sessions/${sid}/revoke`, {
        method: 'POST',
        body: { reason },
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: saKeys.sessions });
    },
  });
}

export function useSaRevokeAllSessions() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ reason, keep_current = true }: { reason: string; keep_current?: boolean }) =>
      saApi<RevokeAllSessionsOut>('/auth/sessions/revoke-all', {
        method: 'POST',
        body: { reason, keep_current },
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: saKeys.sessions });
    },
  });
}

export function useSaLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => saApi<void>('/auth/logout', { method: 'POST' }),
    // Success or failure, drop every cached platform response so nothing outlives the session.
    onSettled: () => {
      qc.removeQueries({ queryKey: saKeys.all });
    },
  });
}

// ---------------------------------------------------------------- companies

export interface CompanyListParams {
  page: number;
  page_size?: number;
  q?: string;
  status?: string;
  plan?: string;
}

export function useCompanies(params: CompanyListParams) {
  return useQuery({
    queryKey: [...saKeys.companies, params],
    queryFn: () => saApi<Paginated<CompanySummary>>(`/companies${toQuery({ page_size: 25, ...params })}`),
    placeholderData: keepPreviousData,
  });
}

export function useCompany(id: string | undefined) {
  return useQuery({
    queryKey: saKeys.company(id ?? ''),
    queryFn: () => saApi<CompanyDetail>(`/companies/${id}`),
    enabled: Boolean(id),
  });
}

export function useCompanyMembers(id: string | undefined, page: number) {
  return useQuery({
    queryKey: [...saKeys.company(id ?? ''), 'members', page],
    queryFn: () => saApi<Paginated<CompanyMember>>(`/companies/${id}/members${toQuery({ page, page_size: 25 })}`),
    enabled: Boolean(id),
    placeholderData: keepPreviousData,
  });
}

export function useCompanyDepartments(id: string | undefined, page: number) {
  return useQuery({
    queryKey: [...saKeys.company(id ?? ''), 'departments', page],
    queryFn: () =>
      saApi<Paginated<CompanyDepartment>>(`/companies/${id}/departments${toQuery({ page, page_size: 25 })}`),
    enabled: Boolean(id),
    placeholderData: keepPreviousData,
  });
}

export function useCompanyLifecycle(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ action, reason }: { action: CompanyAction; reason?: string }) =>
      saApi<LifecycleResult>(`/companies/${id}/${action}`, {
        method: 'POST',
        body: reason ? { reason } : undefined,
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: saKeys.company(id) });
      void qc.invalidateQueries({ queryKey: saKeys.companies });
      void qc.invalidateQueries({ queryKey: saKeys.overview });
    },
  });
}

export function usePurgeCompany(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: PurgeInput) =>
      saApi<PurgeResult>(`/companies/${id}/permanent-delete`, { method: 'POST', body: { ...input } }),
    onSuccess: () => {
      qc.removeQueries({ queryKey: saKeys.company(id) });
      void qc.invalidateQueries({ queryKey: saKeys.companies });
      void qc.invalidateQueries({ queryKey: saKeys.overview });
      void qc.invalidateQueries({ queryKey: saKeys.users });
    },
  });
}

// -------------------------------------------------------------------- users

export interface UserListParams {
  page: number;
  page_size?: number;
  q?: string;
  company_id?: string;
  role?: string;
  is_active?: boolean;
}

export function useUsers(params: UserListParams) {
  return useQuery({
    queryKey: [...saKeys.users, params],
    queryFn: () => saApi<Paginated<PlatformUser>>(`/users${toQuery({ page_size: 25, ...params })}`),
    placeholderData: keepPreviousData,
  });
}

export function useUser(id: string | undefined) {
  return useQuery({
    queryKey: saKeys.user(id ?? ''),
    queryFn: () => saApi<PlatformUser>(`/users/${id}`),
    enabled: Boolean(id),
  });
}

export function useUserAction(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ action, reason }: { action: UserAction; reason?: string }) =>
      saApi<PlatformUser>(`/users/${id}/${action}`, { method: 'POST', body: reason ? { reason } : undefined }),
    onSuccess: (user) => {
      qc.setQueryData(saKeys.user(id), user);
      void qc.invalidateQueries({ queryKey: saKeys.users });
    },
  });
}

// --------------------------------------------------------------- monitoring

export function useOverview() {
  return useQuery({ queryKey: saKeys.overview, queryFn: () => saApi<Overview>('/overview') });
}

export function useWorkflowsMonitoring(days: number) {
  return useQuery({
    queryKey: ['sa', 'workflows', days],
    queryFn: () => saApi<WorkflowsMonitoring>(`/workflows${toQuery({ days })}`),
    placeholderData: keepPreviousData,
  });
}

export function useAiUsage(days: number) {
  return useQuery({
    queryKey: ['sa', 'ai-usage', days],
    queryFn: () => saApi<AiUsage>(`/ai-usage${toQuery({ days })}`),
    placeholderData: keepPreviousData,
  });
}

export function useIntegrations() {
  return useQuery({ queryKey: ['sa', 'integrations'], queryFn: () => saApi<Integrations>('/integrations') });
}

export function useSystemHealth() {
  return useQuery({
    queryKey: ['sa', 'system-health'],
    queryFn: () => saApi<SystemHealth>('/system-health'),
    refetchInterval: 30_000,
  });
}

export interface SecurityLogParams {
  page: number;
  page_size?: number;
  action?: string;
  outcome?: string;
  target_id?: string;
  since?: string;
  until?: string;
}

export function useSecurityLogs(params: SecurityLogParams) {
  return useQuery({
    queryKey: ['sa', 'security-logs', params],
    queryFn: () => saApi<Paginated<SecurityLog>>(`/security-logs${toQuery({ page_size: 25, ...params })}`),
    placeholderData: keepPreviousData,
  });
}
