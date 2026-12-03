import { useLayoutEffect } from 'react';
import { useLocation } from 'react-router-dom';

/**
 * Marks the document as the tenant workspace so styles/workspace.css applies.
 * Platform (Super Admin) routes never get the marker and keep the base tokens in index.css.
 */
export default function SurfaceScope() {
  const { pathname } = useLocation();
  const isPlatform = pathname === '/platform' || pathname.startsWith('/platform/');

  useLayoutEffect(() => {
    const root = document.documentElement;
    if (isPlatform) delete root.dataset.surface;
    else root.dataset.surface = 'workspace';
    return () => {
      delete root.dataset.surface;
    };
  }, [isPlatform]);

  return null;
}
