import type { Metadata } from 'next';
import type { ReactNode } from 'react';
import '../styles/globals.css';
import { Navigation } from '../components/Navigation';

export const metadata: Metadata = { title: 'ППР Intelligence Hub', description: 'Внутренняя аналитика ППР' };

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="ru"><body><Navigation />{children}</body></html>;
}
