/** True only for same-app paths, never protocol-relative, absolute or script URLs. */
export function isSafeInternalPath(path: string | null | undefined): path is string {
  if (!path || !path.startsWith('/') || path.startsWith('//')) return false;
  // Browsers treat "\" as "/" and strip control characters.
  return ![...path].some((ch) => ch === '\\' || ch.charCodeAt(0) < 32);
}
