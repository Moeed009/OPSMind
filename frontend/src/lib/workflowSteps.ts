import {
  Bot,
  Clock,
  Database,
  FileSearch,
  GitBranch,
  Send,
  ShieldAlert,
  Tag,
  type LucideIcon,
} from 'lucide-react';
import type { DeptWorkflowNode } from './scheduleUtils';

export interface StepMeta {
  type: DeptWorkflowNode['type'];
  label: string;
  description: string;
  icon: LucideIcon;
  /** Icon tile classes. AI steps share the brand tint; only human gates get a second hue. */
  tone: string;
}

const AI = 'bg-[var(--primary-soft)] text-[var(--primary)]';
const NEUTRAL = 'bg-[var(--surface-muted)] text-[var(--text-muted)]';
const HUMAN = 'bg-[var(--warning-soft)] text-[var(--warning)]';

export const STEP_GROUPS: { title: string; items: StepMeta[] }[] = [
  {
    title: 'AI',
    items: [
      {
        type: 'classify',
        label: 'Classify',
        description: 'Sort input into labels',
        icon: Tag,
        tone: AI,
      },
      {
        type: 'extract',
        label: 'Extract',
        description: 'Pull structured fields from text',
        icon: FileSearch,
        tone: AI,
      },
      {
        type: 'agent',
        label: 'Agent',
        description: 'Reason, draft or answer',
        icon: Bot,
        tone: AI,
      },
      {
        type: 'retrieve',
        label: 'Retrieve',
        description: 'Search Knowledge Hub or ops data',
        icon: Database,
        tone: AI,
      },
    ],
  },
  {
    title: 'Logic',
    items: [
      {
        type: 'condition',
        label: 'Condition',
        description: 'Branch on true or false',
        icon: GitBranch,
        tone: NEUTRAL,
      },
      {
        type: 'wait',
        label: 'Wait',
        description: 'Delay, or pause until a condition',
        icon: Clock,
        tone: NEUTRAL,
      },
    ],
  },
  {
    title: 'People and apps',
    items: [
      {
        type: 'approval',
        label: 'Approval',
        description: 'Ask a person to review',
        icon: ShieldAlert,
        tone: HUMAN,
      },
      {
        type: 'action',
        label: 'Action',
        description: 'Act in a connected app',
        icon: Send,
        tone: NEUTRAL,
      },
    ],
  },
];

const BY_TYPE = new Map(
  STEP_GROUPS.flatMap((group) => group.items).map((item) => [item.type as string, item]),
);

export function stepMeta(type: string): StepMeta | undefined {
  return BY_TYPE.get(type);
}
