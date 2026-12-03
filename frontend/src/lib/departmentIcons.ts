import { Building2, Cog, Headset, Landmark, Scale, TrendingUp, type LucideIcon } from 'lucide-react';

const ICONS: Record<string, LucideIcon> = {
  support: Headset,
  sales: TrendingUp,
  finance: Landmark,
  legal: Scale,
  operations: Cog,
};

/** Icon for a department type; unknown types fall back to a generic building. */
export function departmentIcon(type: string | null | undefined): LucideIcon {
  return (type && ICONS[type]) || Building2;
}
