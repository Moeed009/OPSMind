import type { ReactNode } from 'react';
import { Bot, Mail, Moon, Send, ShieldCheck, Sun } from 'lucide-react';
import { useTheme } from '../../lib/themeContext';
import { Brand } from './Brand';

const FLOW_STEPS = [
  { icon: Mail, title: 'Trigger', detail: 'A new email reaches the department mailbox' },
  { icon: Bot, title: 'AI worker', detail: 'Classifies the request and drafts a reply' },
  { icon: ShieldCheck, title: 'Approval', detail: 'A reviewer approves, edits or rejects it' },
  { icon: Send, title: 'Action', detail: 'The approved reply goes out' },
];

export function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle?: string;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const { theme, toggleTheme } = useTheme();

  return (
    <div className="flex min-h-screen bg-[var(--bg)] text-[var(--text)]">
      <main className="flex min-w-0 flex-1 flex-col px-5 py-6 sm:px-10">
        <div className="flex items-center justify-between">
          <Brand />
          <button
            type="button"
            onClick={toggleTheme}
            aria-label="Toggle theme"
            className="inline-flex h-9 w-9 cursor-pointer items-center justify-center rounded-[var(--radius-md)] text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-muted)] hover:text-[var(--text)]"
          >
            {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>

        <div className="flex flex-1 items-center justify-center py-10">
          <div className="w-full max-w-[380px]">
            <h1 className="text-2xl font-semibold text-[var(--text)]">{title}</h1>
            {subtitle && <p className="mt-1.5 text-sm text-[var(--text-muted)]">{subtitle}</p>}
            <div className="mt-7 space-y-4">{children}</div>
            {footer && (
              <div className="mt-7 text-center text-[13px] text-[var(--text-muted)]">{footer}</div>
            )}
          </div>
        </div>
      </main>

      <aside className="hidden w-[46%] max-w-[720px] flex-col justify-center border-l border-[var(--border)] bg-[var(--sidebar-bg)] px-12 lg:flex xl:px-20">
        <div className="max-w-md">
          <h2 className="text-[28px] font-semibold leading-[1.2] text-[var(--text)]">
            Put department work on autopilot. Keep people on the decisions.
          </h2>
          <ol className="mt-10">
            {FLOW_STEPS.map((step, index) => (
              <li key={step.title} className="relative flex gap-4 pb-6 last:pb-0">
                {index < FLOW_STEPS.length - 1 && (
                  <span
                    className="absolute bottom-0 left-[19px] top-10 w-px bg-[var(--border-hover)]"
                    aria-hidden="true"
                  />
                )}
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface)] text-[var(--primary)] shadow-[var(--shadow-sm)]">
                  <step.icon className="h-[18px] w-[18px]" />
                </span>
                <div className="pt-0.5">
                  <p className="text-sm font-medium text-[var(--text)]">{step.title}</p>
                  <p className="mt-0.5 text-[13px] text-[var(--text-muted)]">{step.detail}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>
      </aside>
    </div>
  );
}
