import {
  Activity,
  BellRing,
  Building2,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Moon,
  OctagonPause,
  Plug,
  ScrollText,
  ShieldCheck,
  Sparkles,
  Sun,
  Users,
  Workflow,
} from 'lucide-react';
import { useEffect, type ComponentType } from 'react';
import { Link, NavLink, Outlet, useNavigate } from 'react-router-dom';
import { PLATFORM_LOGIN } from '../../lib/saApi';
import { AI_MODE_LABELS, alertLabel } from '../../lib/saFormat';
import { useAiControl, useAlertSummary, useSaLogout, useSaMe } from '../../lib/saHooks';
import { useTheme } from '../../lib/themeContext';
import { Alert, Badge, Button } from '../ui';

interface NavItem {
  to: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  end?: boolean;
}

const PLATFORM_NAV: readonly NavItem[] = [
  { to: '/platform', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/platform/alerts', label: 'Alerts', icon: BellRing },
  { to: '/platform/companies', label: 'Companies', icon: Building2 },
  { to: '/platform/users', label: 'Users', icon: Users },
  { to: '/platform/workflows', label: 'Workflows', icon: Workflow },
  { to: '/platform/operations', label: 'Operations', icon: OctagonPause },
  { to: '/platform/ai-usage', label: 'AI usage', icon: Sparkles },
  { to: '/platform/integrations', label: 'Integrations', icon: Plug },
  { to: '/platform/system-health', label: 'System health', icon: Activity },
  { to: '/platform/security-logs', label: 'Security logs', icon: ScrollText },
  { to: '/platform/security', label: 'Security', icon: KeyRound },
];

function navClass({ isActive }: { isActive: boolean }): string {
  return `flex items-center gap-2.5 whitespace-nowrap rounded-[var(--radius-md)] px-3 py-2 text-sm font-medium transition-colors ${
    isActive
      ? 'bg-[var(--primary-soft)] text-[var(--primary)]'
      : 'text-[var(--text-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--text)]'
  }`;
}

function OpenAlertCount({ to, count }: { to: string; count: number }) {
  if (to !== '/platform/alerts' || count === 0) return null;
  return (
    <Badge variant="danger" size="xs">
      {count}
      <span className="sr-only"> open</span>
    </Badge>
  );
}

export default function PlatformShell() {
  const navigate = useNavigate();
  const me = useSaMe();
  const logout = useSaLogout();
  const ai = useAiControl();
  const alerts = useAlertSummary().data;
  const openAlerts = alerts ? alerts.critical + alerts.warning : 0;
  const aiMode = ai.data?.mode ?? 'default';
  const { theme, toggleTheme } = useTheme();

  useEffect(() => {
    const previous = document.title;
    document.title = 'Platform admin - OpsMind';
    return () => {
      document.title = previous;
    };
  }, []);

  function signOut() {
    logout.mutate(undefined, {
      onSettled: () => navigate(PLATFORM_LOGIN, { replace: true }),
    });
  }

  return (
    <div className="flex min-h-screen w-full bg-[var(--bg)] text-[var(--text)]">
      <aside className="hidden w-56 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--surface)] md:flex">
        <div className="flex h-14 items-center gap-2.5 border-b border-[var(--border)] px-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-[var(--radius-lg)] bg-[var(--warning-soft)] text-[var(--warning)]">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <span className="block text-sm font-bold tracking-tight">OpsMind</span>
            <span className="block text-[10px] font-medium uppercase tracking-wider text-[var(--warning)]">
              Platform admin
            </span>
          </div>
        </div>
        <nav aria-label="Platform" className="flex-1 space-y-1 p-3">
          {PLATFORM_NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} className={navClass}>
              <Icon className="h-4 w-4 shrink-0" />
              {label}
              <OpenAlertCount to={to} count={openAlerts} />
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 border-b border-[var(--border)] bg-[var(--surface)]/95 backdrop-blur">
          <div className="flex h-14 items-center justify-between gap-3 px-4 sm:px-6">
            <div className="flex items-center gap-2 md:hidden">
              <ShieldCheck className="h-4 w-4 text-[var(--warning)]" />
              <span className="text-sm font-bold">OpsMind</span>
            </div>
            <Badge variant="warning" size="xs" className="hidden uppercase md:inline-flex">
              Platform admin
            </Badge>
            <div className="ml-auto flex items-center gap-2">
              <span className="hidden max-w-[16rem] truncate text-xs text-[var(--text-muted)] sm:block" title={me.data?.email}>
                {me.data?.email}
              </span>
              <button
                type="button"
                onClick={toggleTheme}
                aria-label="Toggle theme"
                className="inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-[var(--text-muted)] hover:text-[var(--text)]"
              >
                {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
              </button>
              <Button variant="outline" size="sm" onClick={signOut} loading={logout.isPending}>
                <LogOut className="h-3.5 w-3.5" />
                Sign out
              </Button>
            </div>
          </div>
          <nav
            aria-label="Platform sections"
            className="flex gap-1 overflow-x-auto border-t border-[var(--border)] px-3 py-2 md:hidden"
          >
            {PLATFORM_NAV.map(({ to, label, icon: Icon, end }) => (
              <NavLink key={to} to={to} end={end} className={navClass}>
                <Icon className="h-4 w-4 shrink-0" />
                {label}
                <OpenAlertCount to={to} count={openAlerts} />
              </NavLink>
            ))}
          </nav>
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6">
          {alerts && alerts.critical > 0 && (
            <div className="mb-4">
              <Alert kind="error">
                Critical: {alerts.critical_kinds.map(alertLabel).join('; ')}.{' '}
                <Link to="/platform/alerts" className="underline">
                  Open Alerts
                </Link>
              </Alert>
            </div>
          )}
          {aiMode !== 'default' && (
            <div className="mb-4">
              <Alert kind={aiMode === 'all_off' ? 'error' : 'warning'}>
                AI override active for every company: {AI_MODE_LABELS[aiMode]}.{' '}
                <Link to="/platform/operations" className="underline">
                  Open Operations
                </Link>
              </Alert>
            </div>
          )}
          <Outlet />
        </main>
      </div>
    </div>
  );
}
