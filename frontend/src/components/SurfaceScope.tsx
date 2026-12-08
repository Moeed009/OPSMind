import { useLayoutEffect } from 'react';
import { useLocation } from 'react-router-dom';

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
