const KEY = 'opsmind.tenantId';
const listeners = new Set<() => void>();

// F4-01: another tab switching tenant writes the same localStorage key; notify this tab too so it
// re-renders and drops cached data instead of silently sending requests for the other tenant.
if (typeof window !== 'undefined') {
  window.addEventListener('storage', (event) => {
    if (event.key === KEY || event.key === null) listeners.forEach((listener) => listener());
  });
}

export function getTenantId(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function setTenantId(id: string | null): void {
  try {
    if (id) localStorage.setItem(KEY, id);
    else localStorage.removeItem(KEY);
  } catch {
  }
  listeners.forEach((listener) => listener());
}

export function subscribeTenant(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
