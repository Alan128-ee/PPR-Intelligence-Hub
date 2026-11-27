'use client';

import Link from 'next/link';
import { useEffect, useState, type ReactNode } from 'react';
import { Archive, CalendarDays, FileSearch, FileText, Gauge, Newspaper, Search, Settings, UsersRound, type LucideIcon } from 'lucide-react';
import { api, type EventRecord } from '../services/api';

export const topics = { company: 'ППР', fuel: 'Топливный рынок', competitors: 'Конкуренты', law: 'Законодательство' };
export const topicName = (key: string) => topics[key as keyof typeof topics] ?? key;

const pageIcons: Record<string, LucideIcon> = {
  'Новости': Newspaper,
  'Умный поиск': Search,
  'Дайджесты': FileText,
  'Архив': Archive,
  'Источники': FileSearch,
  'Конкуренты': UsersRound,
  'Календарь': CalendarDays,
  'Администрирование': Settings,
  'Вход администратора': Settings,
  'Аналитика события': Gauge,
  'Выпуск дайджеста': FileText,
};

export function useEndpoint<T>(path: string | null) {
  const [state, setState] = useState<{ path: string; data?: T; error?: string; attempt: number }>();
  const [attempt, update] = useState(0);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    api<T>(path, { signal: controller.signal }).then(data => setState({ path, data, attempt })).catch((failure: Error) => {
      if (!controller.signal.aborted) setState({ path, error: failure.message, attempt });
    });
    return () => controller.abort();
  }, [path, attempt]);
  return { ...(state?.path === path && state.attempt === attempt ? state : {}), retry: () => update(count => count + 1) };
}

export function Shell({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  const status = useEndpoint<{mode: string}>('status');
  const Icon = pageIcons[title] ?? Gauge;
  return <main id="main" tabIndex={-1} className="app-page"><section className="app-page-hero">
    <span className="badge">{!status.data ? 'Определение набора данных…' : status.data.mode === 'LIVE' ? 'LIVE · Сохранённые проверенные публикации' : 'DEMO · Учебные данные'}</span>
    <div className="app-page-title"><span className="app-page-icon" aria-hidden="true"><Icon size={22} strokeWidth={1.6} /></span><h1>{title}</h1></div>
    {hint && <p className="hint">{hint}</p>}
  </section>{children}</main>;
}

export function Result<T>({ state, children }: { state: { data?: T; error?: string; retry: () => void }; children: (data: T) => ReactNode }) {
  if (state.error) return <div role="alert">{state.error} <button onClick={state.retry}>Повторить</button></div>;
  return state.data === undefined ? <p role="status">Загрузка…</p> : children(state.data);
}

export function EventList({ events, empty = 'За выбранный период событий нет.' }: { events: EventRecord[]; empty?: string }) {
  return events.length ? events.map(item => <article key={item.id}><div className="meta"><time dateTime={item.publication_date}>{item.publication_date}</time> · {topicName(item.topic)} · {item.score}/100 · {item.mode}</div>
    <h3><Link href={`/news/${item.id}`}>{item.title}</Link></h3><p>{item.summary}</p></article>) : <p className="hint">{empty}</p>;
}

export function TopicOptions() { return Object.entries(topics).map(([key, label]) => <option key={key} value={key}>{label}</option>); }

export function params(form: HTMLFormElement) {
  const query = new URLSearchParams();
  new FormData(form).forEach((value, key) => { if (typeof value === 'string' && value.trim()) query.append(key, value.trim()); });
  return query;
}
