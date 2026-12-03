import * as RadixTabs from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';

export interface TabsProps {
  value?: string;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  children: ReactNode;
  className?: string;
}

export function Tabs({ value, defaultValue, onValueChange, children, className = '' }: TabsProps) {
  return (
    <RadixTabs.Root
      value={value}
      defaultValue={defaultValue}
      onValueChange={onValueChange}
      className={className}
    >
      {children}
    </RadixTabs.Root>
  );
}

export function TabsList({ children, className = '' }: { children: ReactNode; className?: string }) {
  return (
    <RadixTabs.List
      className={`flex max-w-full items-center gap-5 overflow-x-auto overflow-y-hidden border-b border-[var(--border)] ${className}`}
    >
      {children}
    </RadixTabs.List>
  );
}

export function TabsTrigger({
  value,
  children,
  className = '',
}: {
  value: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <RadixTabs.Trigger
      value={value}
      className={`relative inline-flex h-10 shrink-0 items-center justify-center text-sm font-medium text-[var(--text-muted)] transition-colors cursor-pointer hover:text-[var(--text)] focus-visible:outline-offset-[-2px] data-[state=active]:text-[var(--text)] after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:rounded-full data-[state=active]:after:bg-[var(--primary-solid)] ${className}`}
    >
      {children}
    </RadixTabs.Trigger>
  );
}

export function TabsContent({
  value,
  children,
  className = '',
}: {
  value: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <RadixTabs.Content value={value} className={`mt-5 focus:outline-none ${className}`}>
      {children}
    </RadixTabs.Content>
  );
}
