import { describe, expect, it } from 'vitest';
import { isSafeInternalPath } from './safePath';

describe('isSafeInternalPath', () => {
  it.each(['/settings', '/departments/1?tab=approvals'])('allows %s', (path) => {
    expect(isSafeInternalPath(path)).toBe(true);
  });
  it.each(['', null, undefined, '//evil.com', '/\\evil.com', '/\t/evil.com', 'https://evil.com', 'javascript:alert(1)'])(
    'rejects %s',
    (path) => {
      expect(isSafeInternalPath(path)).toBe(false);
    },
  );
});
