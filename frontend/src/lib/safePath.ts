export function isSafeInternalPath(path: string | null | undefined): path is string {
  if (!path || !path.startsWith('/') || path.startsWith('//')) return false;
  return ![...path].some((ch) => ch === '\\' || ch.charCodeAt(0) < 32);
}
