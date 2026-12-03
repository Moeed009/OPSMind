import { ChevronRight } from 'lucide-react';
import { Fragment } from 'react';
import { Link, matchPath, useLocation } from 'react-router-dom';
import { useDepartmentDashboard } from '../../lib/departmentsApi';
import { useDeptWorkflow } from '../../lib/deptWorkflowsApi';

const SECTION_LABELS: Record<string, string> = {
  '/': 'Overview',
  '/departments': 'Departments',
  '/connectors': 'Connectors',
  '/knowledge': 'Knowledge',
  '/members': 'Members',
  '/settings': 'Settings',
};

interface Crumb {
  label: string;
  to?: string;
}

function CrumbTrail({ crumbs }: { crumbs: Crumb[] }) {
  return (
    <nav aria-label="Breadcrumb" className="hidden min-w-0 md:block">
      <ol className="flex min-w-0 items-center gap-1 text-[13px]">
        {crumbs.map((crumb, index) => {
          const isLast = index === crumbs.length - 1;
          return (
            <Fragment key={`${index}-${crumb.label}`}>
              {index > 0 && (
                <li aria-hidden="true">
                  <ChevronRight className="h-3.5 w-3.5 text-[var(--text-subtle)]" />
                </li>
              )}
              <li className="min-w-0">
                {crumb.to && !isLast ? (
                  <Link
                    to={crumb.to}
                    className="block max-w-40 truncate rounded px-1 py-0.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-muted)] hover:text-[var(--text)]"
                  >
                    {crumb.label}
                  </Link>
                ) : (
                  <span
                    aria-current={isLast ? 'page' : undefined}
                    className="block max-w-56 truncate px-1 font-medium text-[var(--text)]"
                  >
                    {crumb.label}
                  </span>
                )}
              </li>
            </Fragment>
          );
        })}
      </ol>
    </nav>
  );
}

/** Shares query keys with the department pages, so it adds no requests of its own. */
function DepartmentCrumbs({ departmentId, workflowId }: { departmentId: string; workflowId?: string }) {
  const { data: dashboard } = useDepartmentDashboard(departmentId);
  const { data: workflow } = useDeptWorkflow(departmentId, workflowId ?? '');

  const crumbs: Crumb[] = [
    { label: 'Departments', to: '/departments' },
    { label: dashboard?.department.name ?? 'Department', to: `/departments/${departmentId}` },
  ];
  if (workflowId) crumbs.push({ label: workflow?.name ?? 'Workflow' });
  return <CrumbTrail crumbs={crumbs} />;
}

export default function Breadcrumbs() {
  const { pathname } = useLocation();
  const match =
    matchPath('/departments/:id/workflows/:wfId', pathname) ?? matchPath('/departments/:id', pathname);

  if (match?.params.id) {
    const params = match.params as { id: string; wfId?: string };
    return <DepartmentCrumbs departmentId={params.id} workflowId={params.wfId} />;
  }
  const label = SECTION_LABELS[pathname];
  return label ? <CrumbTrail crumbs={[{ label }]} /> : null;
}
