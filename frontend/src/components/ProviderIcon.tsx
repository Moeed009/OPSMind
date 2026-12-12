import {
  BookText,
  Calendar,
  Camera,
  FileSpreadsheet,
  Globe,
  HardDrive,
  Hash,
  Mail,
  Plug,
  Share2,
  UsersRound,
  type LucideIcon,
} from 'lucide-react';

const ICONS: Record<string, LucideIcon> = {
  gmail: Mail,
  google_drive: HardDrive,
  google_calendar: Calendar,
  google_sheets: FileSpreadsheet,
  slack: Hash,
  hubspot: UsersRound,
  zoho_books: BookText,
  linkedin: Share2,
  facebook: Globe,
  instagram: Camera,
};

export function ProviderIcon({ provider }: { provider: string }) {
  const Icon = ICONS[provider.toLowerCase()] ?? Plug;
  return (
    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface-muted)] text-[var(--text-muted)]">
      <Icon className="h-[18px] w-[18px]" />
    </span>
  );
}
