// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it } from 'vitest';
import SurfaceScope from './SurfaceScope';

const surfaceAt = (path: string) => {
  render(
    <MemoryRouter initialEntries={[path]}>
      <SurfaceScope />
    </MemoryRouter>,
  );
  return document.documentElement.dataset.surface;
};

describe('SurfaceScope', () => {
  afterEach(cleanup);

  it.each(['/', '/login', '/departments/d1', '/settings'])('styles %s as workspace', (path) => {
    expect(surfaceAt(path)).toBe('workspace');
  });

  it.each(['/platform', '/platform/login', '/platform/companies'])(
    'leaves Super Admin %s untouched',
    (path) => {
      expect(surfaceAt(path)).toBeUndefined();
    },
  );
});
