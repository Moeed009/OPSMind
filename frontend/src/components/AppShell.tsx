import * as RadixDialog from '@radix-ui/react-dialog';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  BookOpen,
  Building2,
  ChevronsUpDown,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  PanelLeft,
  PanelLeftClose,
  Plug,
  Settings,
  Sun,
  Users,
  X,
} from 'lucide-react';
import { useState, type ComponentType } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { departmentIcon } from '../lib/departmentIcons';
import { useDepartments } from '../lib/departmentsApi';
import { useActiveTenant, useMe } from '../lib/hooks';
import { setTenantId } from '../lib/tenant';
import { useTheme } from '../lib/themeContext';
import { REGION_LABELS } from '../lib/types';
import Breadcrumbs from './shell/Breadcrumbs';
import CommandMenu from './shell/CommandMenu';
import NotificationBell from './NotificationBell';
import TenantSwitcher from './TenantSwitcher';
import { Avatar, Brand, BrandMark, RoleBadge, StatusDot, Tooltip } from './kit';

interface NavItem {
  label: string;
  to: string;
  icon: ComponentType<{ className?: string }>;
  adminOnly?: boolean;
}

const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: 'Workspace',
    items: [
      { label: 'Overview', to: '/', icon: LayoutDashboard },
      { label: 'Departments', to: '/departments', icon: Building2 },
    ],
  },
  {
    label: 'Resources',
    items: [
      { label: 'Connectors', to: '/connectors', icon: Plug },
      { label: 'Knowledge Base', to: '/knowledge', icon: BookOpen },
    ],
  },
  {
    label: 'Company',
    items: [
      { label: 'Members', to: '/members', icon: Users },
      { label: 'Settings', to: '/settings', icon: Settings, adminOnly: true },
    ],
  },
];

const ICON_BUTTON =
  'inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-[var(--radius-md)] text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-muted)] hover:text-[var(--text)]';

const MENU_ITEM =
  'flex h-8 cursor-pointer items-center gap-2.5 rounded-[var(--radius-md)] px-2.5 text-[13px] text-[var(--text)] outline-none data-[highlighted]:bg-[var(--surface-muted)]';

function NavRow({
  item,
  collapsed,
  active,
  trailing,
  onClick,
}: {
  item: NavItem;
  collapsed: boolean;
  active: boolean;
  trailing?: React.ReactNode;
  onClick?: () => void;
}) {
  const Icon = item.icon;
  const link = (
    <NavLink
      to={item.to}
      onClick={onClick}
      aria-label={collapsed ? item.label : undefined}
      className={`flex h-8 items-center gap-2.5 rounded-[var(--radius-md)] text-[13px] transition-colors ${
        collapsed ? 'justify-center' : 'px-2.5'
      } ${
        active
          ? 'bg-[var(--surface)] font-medium text-[var(--text)] shadow-[inset_2px_0_0_var(--signal),var(--shadow-xs)] ring-1 ring-[var(--border)]'
          : 'text-[var(--text-muted)] hover:bg-[color-mix(in_srgb,var(--text)_5%,transparent)] hover:text-[var(--text)]'
      }`}
    >
      <Icon
        className={`h-4 w-4 shrink-0 ${active ? 'text-[var(--primary)]' : 'text-[var(--text-subtle)]'}`}
      />
      {!collapsed && <span className="min-w-0 flex-1 truncate">{item.label}</span>}
      {!collapsed && trailing}
    </NavLink>
  );
  return (
    <li>
      {collapsed ? (
        <Tooltip content={item.label} side="right">
          {link}
        </Tooltip>
      ) : (
        link
      )}
    </li>
  );
}

function SidebarNav({
  label,
  collapsed,
  isAdmin,
  onNavigate,
}: {
  label: string;
  collapsed: boolean;
  isAdmin: boolean;
  onNavigate?: () => void;
}) {
  const { pathname } = useLocation();
  const { data } = useDepartments();
  const departments = (Array.isArray(data) ? data : []).filter((d) => d.status !== 'archived');

  const isActive = (to: string) =>
    to === '/'
      ? pathname === '/'
      : to === '/departments'
        ? pathname === to ||
          (pathname.startsWith(`${to}/`) && !departments.some((d) => pathname.startsWith(`${to}/${d.id}`)))
        : pathname.startsWith(to);

  return (
    <nav aria-label={label} className="space-y-5">
      {NAV_GROUPS.map((group) => (
        <div key={group.label}>
          {!collapsed && (
            <p className="px-2.5 pb-1.5 font-mono text-[10.5px] font-medium uppercase tracking-[0.1em] text-[var(--text-subtle)]">{group.label}</p>
          )}
          <ul className="space-y-0.5">
            {group.items
              .filter((item) => !item.adminOnly || isAdmin)
              .map((item) => (
                <NavRow
                  key={item.to}
                  item={item}
                  collapsed={collapsed}
                  active={isActive(item.to)}
                  onClick={onNavigate}
                />
              ))}
            {group.label === 'Workspace' && departments.length > 0 && (
              <li>
                <ul
                  aria-label="Departments"
                  className={`space-y-0.5 ${collapsed ? 'pt-0.5' : 'ml-[17px] border-l border-[var(--border)] pl-2 pt-0.5'}`}
                >
                  {departments.map((dept) => {
                    const to = `/departments/${dept.id}`;
                    return (
                      <NavRow
                        key={dept.id}
                        item={{ label: dept.name, to, icon: departmentIcon(dept.department_type) }}
                        collapsed={collapsed}
                        active={pathname === to || pathname.startsWith(`${to}/`)}
                        onClick={onNavigate}
                        trailing={
                          dept.status === 'inactive' ? (
                            <span className="text-[11px] text-[var(--text-subtle)]">Off</span>
                          ) : undefined
                        }
                      />
                    );
                  })}
                </ul>
              </li>
            )}
          </ul>
        </div>
      ))}
    </nav>
  );
}

export default function AppShell() {
  const { data: me } = useMe();
  const { active } = useActiveTenant();
  const { theme, toggleTheme } = useTheme();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => window.localStorage.getItem('opsmind_sidebar_collapsed') === 'true',
  );

  const toggleSidebar = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      window.localStorage.setItem('opsmind_sidebar_collapsed', String(next));
      return next;
    });
  };

  const isAdminOrOwner = active?.role === 'owner' || active?.role === 'admin';

  const logout = useMutation({
    mutationFn: () => api('/auth/logout', { method: 'POST' }),
    onMutate: () => {
      void queryClient.cancelQueries();
    },
    onSettled: () => {
      setTenantId(null);
      queryClient.clear();
      navigate('/login', { replace: true });
    },
  });

  const displayName = me?.full_name || me?.email || 'User';

  const isCanvasRoute = /^\/departments\/[^/]+\/workflows\/[^/]+/.test(location.pathname);

  const commandPages = NAV_GROUPS.flatMap((group) => group.items).filter(
    (item) => !item.adminOnly || isAdminOrOwner,
  );

  const ThemeIcon = theme === 'dark' ? Sun : Moon;
  const SidebarIcon = sidebarCollapsed ? PanelLeft : PanelLeftClose;

  return (
    <div className="flex min-h-screen w-full overflow-x-clip bg-[var(--bg)] text-[var(--text)]">
      <a
        href="#main-content"
        className="sr-only z-50 rounded-[var(--radius-md)] bg-[var(--surface)] px-3 py-2 text-sm font-medium focus:not-sr-only focus:fixed focus:left-3 focus:top-3"
      >
        Skip to content
      </a>

      <aside
        aria-label="Sidebar navigation"
        className={`sticky top-0 hidden h-screen shrink-0 flex-col border-r border-[var(--sidebar-border)] bg-[var(--sidebar-bg)] transition-[width] duration-200 md:flex ${
          sidebarCollapsed ? 'w-[60px]' : 'w-60'
        }`}
      >
        <NavLink
          to="/"
          aria-label="Coreflow home"
          className={`flex h-14 shrink-0 items-center ${sidebarCollapsed ? 'justify-center' : 'px-4'}`}
        >
          {sidebarCollapsed ? <BrandMark /> : <Brand />}
        </NavLink>

        <div className="flex-1 overflow-y-auto px-3 py-3">
          <SidebarNav
            label="Primary navigation"
            collapsed={sidebarCollapsed}
            isAdmin={isAdminOrOwner}
          />
        </div>

        {!sidebarCollapsed && active && (
          <div className="flex items-center gap-2 border-t border-[var(--sidebar-border)] px-5 py-3 text-xs text-[var(--text-subtle)]">
            <StatusDot tone="success" />
            <span className="truncate">{REGION_LABELS[active.region] ?? active.region} data region</span>
          </div>
        )}
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--bg)_88%,transparent)] backdrop-blur-md">
          <div className="flex h-14 items-center justify-between gap-3 px-3 sm:px-4">
            <div className="flex min-w-0 flex-1 items-center gap-2">
              <button
                type="button"
                onClick={() => setMobileMenuOpen((prev) => !prev)}
                aria-label="Toggle navigation menu"
                aria-expanded={mobileMenuOpen}
                className={`${ICON_BUTTON} md:hidden`}
              >
                <Menu className="h-[18px] w-[18px]" />
              </button>
              <Tooltip content={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'} side="bottom">
                <button
                  type="button"
                  onClick={toggleSidebar}
                  aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                  className={`${ICON_BUTTON} max-md:hidden`}
                >
                  <SidebarIcon className="h-4 w-4" />
                </button>
              </Tooltip>
              <TenantSwitcher />
              <span className="hidden text-[var(--border-hover)] md:inline" aria-hidden="true">
                /
              </span>
              <Breadcrumbs />
            </div>

            <div className="flex shrink-0 items-center gap-1">
              <CommandMenu pages={commandPages} />
              <NotificationBell />
              <Tooltip
                content={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
                side="bottom"
              >
                <button
                  type="button"
                  onClick={toggleTheme}
                  aria-label="Toggle theme"
                  className={ICON_BUTTON}
                >
                  <ThemeIcon className="h-4 w-4" />
                </button>
              </Tooltip>

              <DropdownMenu.Root>
                <DropdownMenu.Trigger asChild>
                  <button
                    type="button"
                    aria-label="User menu"
                    className="ml-1 flex cursor-pointer items-center gap-1 rounded-full transition-colors hover:bg-[var(--surface-muted)] lg:pr-1.5"
                  >
                    <Avatar name={displayName} />
                    <ChevronsUpDown className="hidden h-3.5 w-3.5 text-[var(--text-subtle)] lg:block" />
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content
                    align="end"
                    sideOffset={8}
                    className="ws-pop z-50 w-60 rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface-elevated)] p-1.5 shadow-[var(--shadow-md)]"
                  >
                    <div className="flex items-start justify-between gap-3 px-2.5 py-2">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium text-[var(--text)]">
                          {me?.full_name || 'Workspace user'}
                        </p>
                        <p className="truncate text-xs text-[var(--text-muted)]">{me?.email}</p>
                      </div>
                      {active && <RoleBadge role={active.role} scope="company" />}
                    </div>
                    <DropdownMenu.Separator className="my-1 h-px bg-[var(--border)]" />
                    {isAdminOrOwner && (
                      <DropdownMenu.Item onSelect={() => navigate('/settings')} className={MENU_ITEM}>
                        <Settings className="h-4 w-4 text-[var(--text-subtle)]" />
                        Settings
                      </DropdownMenu.Item>
                    )}
                    <DropdownMenu.Item onSelect={toggleTheme} className={MENU_ITEM}>
                      <ThemeIcon className="h-4 w-4 text-[var(--text-subtle)]" />
                      {theme === 'dark' ? 'Light mode' : 'Dark mode'}
                    </DropdownMenu.Item>
                    <DropdownMenu.Separator className="my-1 h-px bg-[var(--border)]" />
                    <DropdownMenu.Item onSelect={() => logout.mutate()} className={MENU_ITEM}>
                      <LogOut className="h-4 w-4 text-[var(--text-subtle)]" />
                      Log out
                    </DropdownMenu.Item>
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
            </div>
          </div>
        </header>

        <RadixDialog.Root open={mobileMenuOpen} onOpenChange={setMobileMenuOpen}>
          <RadixDialog.Portal>
            <RadixDialog.Overlay className="ws-fade fixed inset-0 z-40 bg-black/45 md:hidden" />
            <RadixDialog.Content
              aria-describedby={undefined}
              className="ws-slide-left fixed inset-y-0 left-0 z-50 flex w-[min(18rem,86vw)] flex-col border-r border-[var(--sidebar-border)] bg-[var(--sidebar-bg)] shadow-[var(--shadow-lg)] focus:outline-none md:hidden"
            >
              <RadixDialog.Title className="sr-only">Mobile navigation</RadixDialog.Title>
              <div className="flex h-14 shrink-0 items-center justify-between px-4">
                <Brand />
                <RadixDialog.Close asChild>
                  <button type="button" aria-label="Close navigation menu" className={ICON_BUTTON}>
                    <X className="h-4 w-4" />
                  </button>
                </RadixDialog.Close>
              </div>
              <div className="flex-1 overflow-y-auto px-3 py-3">
                <SidebarNav
                  label="Mobile primary navigation"
                  collapsed={false}
                  isAdmin={isAdminOrOwner}
                  onNavigate={() => setMobileMenuOpen(false)}
                />
              </div>
              <div className="flex items-center gap-2.5 border-t border-[var(--sidebar-border)] px-4 py-3">
                <Avatar name={displayName} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[13px] font-medium text-[var(--text)]">{displayName}</p>
                  {active && (
                    <p className="text-xs capitalize text-[var(--text-muted)]">
                      {active.role === 'viewer' ? 'Member' : active.role}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  aria-label="Log out"
                  onClick={() => logout.mutate()}
                  className={ICON_BUTTON}
                >
                  <LogOut className="h-4 w-4" />
                </button>
              </div>
            </RadixDialog.Content>
          </RadixDialog.Portal>
        </RadixDialog.Root>

        <main
          id="main-content"
          className={
            isCanvasRoute
              ? 'flex w-full min-w-0 flex-1 flex-col'
              : 'reveal-page mx-auto w-full min-w-0 max-w-[1240px] flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8'
          }
        >
          <Outlet />
        </main>
      </div>
    </div>
  );
}
