import {
  Building2,
  Cog,
  Headset,
  Landmark,
  Megaphone,
  Scale,
  TrendingUp,
  type LucideIcon,
} from 'lucide-react';

const ICONS: Record<string, LucideIcon> = {
  support: Headset,
  sales: TrendingUp,
  finance: Landmark,
  legal: Scale,
  operations: Cog,
  marketing: Megaphone,
};

export function departmentIcon(type: string | null | undefined): LucideIcon {
  return (type && ICONS[type]) || Building2;
}
