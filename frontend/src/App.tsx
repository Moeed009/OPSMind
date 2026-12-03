import { lazy, Suspense } from 'react';
import { Route, Routes } from 'react-router-dom';
import AppShell from './components/AppShell';
import { PlatformPublicOnly, RequireSuperAdmin } from './components/platform/platformRoutes';
import PlatformShell from './components/platform/PlatformShell';
import { ProtectedRoute, PublicOnlyRoute, RequireCompany } from './components/routes';
import { Skeleton } from './components/ui';

const AcceptInvitePage = lazy(() => import('./pages/AcceptInvitePage'));
const ConnectionsPage = lazy(() => import('./pages/ConnectionsPage'));
const DashboardPage = lazy(() => import('./pages/DashboardPage'));
const DepartmentDetailPage = lazy(() => import('./pages/DepartmentDetailPage'));
const DeptWorkflowBuilderPage = lazy(() => import('./pages/DeptWorkflowBuilderPage'));
const DepartmentsPage = lazy(() => import('./pages/DepartmentsPage'));
const ForgotPasswordPage = lazy(() => import('./pages/ForgotPasswordPage'));
const KnowledgeBasePage = lazy(() => import('./pages/KnowledgeBasePage'));
const LoginPage = lazy(() => import('./pages/LoginPage'));
const MembersPage = lazy(() => import('./pages/MembersPage'));
const NotFoundPage = lazy(() => import('./pages/NotFoundPage'));
const OnboardingPage = lazy(() => import('./pages/OnboardingPage'));
const ResetPasswordPage = lazy(() => import('./pages/ResetPasswordPage'));
const SettingsPage = lazy(() => import('./pages/SettingsPage'));
const SignupPage = lazy(() => import('./pages/SignupPage'));

// Platform (Super Admin) console: separate session, separate route tree under /platform.
const PlatformAlertsPage = lazy(() => import('./pages/platform/PlatformAlertsPage'));
const PlatformAiUsagePage = lazy(() => import('./pages/platform/PlatformAiUsagePage'));
const PlatformCompaniesPage = lazy(() => import('./pages/platform/PlatformCompaniesPage'));
const PlatformCompanyDetailPage = lazy(() => import('./pages/platform/PlatformCompanyDetailPage'));
const PlatformIntegrationsPage = lazy(() => import('./pages/platform/PlatformIntegrationsPage'));
const PlatformLoginPage = lazy(() => import('./pages/platform/PlatformLoginPage'));
const PlatformMfaSetupPage = lazy(() => import('./pages/platform/PlatformMfaSetupPage'));
const PlatformOperationsPage = lazy(() => import('./pages/platform/PlatformOperationsPage'));
const PlatformOverviewPage = lazy(() => import('./pages/platform/PlatformOverviewPage'));
const PlatformSecurityLogsPage = lazy(() => import('./pages/platform/PlatformSecurityLogsPage'));
const PlatformSecurityPage = lazy(() => import('./pages/platform/PlatformSecurityPage'));
const PlatformSystemHealthPage = lazy(() => import('./pages/platform/PlatformSystemHealthPage'));
const PlatformUserDetailPage = lazy(() => import('./pages/platform/PlatformUserDetailPage'));
const PlatformUsersPage = lazy(() => import('./pages/platform/PlatformUsersPage'));
const PlatformWorkflowsPage = lazy(() => import('./pages/platform/PlatformWorkflowsPage'));

export function RouteSkeleton() {
  return (
    <div role="status" aria-label="Loading page" className="space-y-4 p-6">
      <Skeleton className="h-8 w-56" />
      <Skeleton className="h-4 w-80" />
      <div className="grid grid-cols-1 gap-4 pt-2 sm:grid-cols-3">
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-28 w-full" />
      </div>
    </div>
  );
}

export default function App() {
  return (
    <Suspense fallback={<RouteSkeleton />}>
      <Routes>
        <Route element={<PublicOnlyRoute />}>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/signup" element={<SignupPage />} />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        </Route>

        <Route path="/reset-password" element={<ResetPasswordPage />} />
        <Route path="/accept-invite" element={<AcceptInvitePage />} />
        <Route path="/accept-invitation" element={<AcceptInvitePage />} />

        <Route element={<ProtectedRoute />}>
          <Route path="/onboarding" element={<OnboardingPage />} />
          <Route element={<RequireCompany />}>
            <Route element={<AppShell />}>
              <Route index element={<DashboardPage />} />
              <Route path="departments" element={<DepartmentsPage />} />
              <Route path="departments/:id" element={<DepartmentDetailPage />} />
              <Route path="departments/:id/workflows/:wfId" element={<DeptWorkflowBuilderPage />} />
              <Route path="connectors" element={<ConnectionsPage />} />
              <Route path="knowledge" element={<KnowledgeBasePage />} />
              <Route path="members" element={<MembersPage />} />
              <Route path="settings" element={<SettingsPage />} />
            </Route>
          </Route>
        </Route>

        <Route path="/platform">
          <Route element={<PlatformPublicOnly />}>
            <Route path="login" element={<PlatformLoginPage />} />
          </Route>
          <Route element={<RequireSuperAdmin />}>
            <Route path="mfa-setup" element={<PlatformMfaSetupPage />} />
            <Route element={<PlatformShell />}>
              <Route index element={<PlatformOverviewPage />} />
              <Route path="companies" element={<PlatformCompaniesPage />} />
              <Route path="companies/:id" element={<PlatformCompanyDetailPage />} />
              <Route path="users" element={<PlatformUsersPage />} />
              <Route path="users/:id" element={<PlatformUserDetailPage />} />
              <Route path="workflows" element={<PlatformWorkflowsPage />} />
              <Route path="alerts" element={<PlatformAlertsPage />} />
              <Route path="operations" element={<PlatformOperationsPage />} />
              <Route path="ai-usage" element={<PlatformAiUsagePage />} />
              <Route path="integrations" element={<PlatformIntegrationsPage />} />
              <Route path="system-health" element={<PlatformSystemHealthPage />} />
              <Route path="security-logs" element={<PlatformSecurityLogsPage />} />
              <Route path="security" element={<PlatformSecurityPage />} />
            </Route>
          </Route>
        </Route>

        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Suspense>
  );
}
