// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { getTenantId, setTenantId, subscribeTenant } from './tenant';

describe('tenant store (F4-01)', () => {
  it('notifies subscribers when another tab changes the tenant', () => {
    const listener = vi.fn();
    const unsubscribe = subscribeTenant(listener);
    localStorage.setItem('opsmind.tenantId', 'tenant-b'); // written by another tab
    window.dispatchEvent(new StorageEvent('storage', { key: 'opsmind.tenantId', newValue: 'tenant-b' }));
    expect(listener).toHaveBeenCalledTimes(1);
    expect(getTenantId()).toBe('tenant-b');
    unsubscribe();
  });

  it('ignores unrelated storage keys', () => {
    const listener = vi.fn();
    const unsubscribe = subscribeTenant(listener);
    window.dispatchEvent(new StorageEvent('storage', { key: 'theme', newValue: 'dark' }));
    expect(listener).not.toHaveBeenCalled();
    unsubscribe();
  });

  it('notifies on same-tab changes', () => {
    const listener = vi.fn();
    const unsubscribe = subscribeTenant(listener);
    setTenantId('tenant-c');
    expect(listener).toHaveBeenCalledTimes(1);
    unsubscribe();
  });
});
