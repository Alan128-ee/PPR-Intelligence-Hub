'use client';

import Link from 'next/link';
import { Building2, Fuel, Scale, Truck } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { api, json, type News, type Status } from '../services/api';
import { EventList, Shell, Result, useEndpoint, topics, params } from './common';
import { JobPanel, useAction } from './jobs';

const icons = { company: Building2, fuel: Fuel, competitors: Truck, law: Scale };

export function Dashboard() {
  const news = useEndpoint<News>('news?page_size=5');
  const status = useEndpoint<Status>('status');
  const router = useRouter();
  const refresh = useAction(() => api<{ job_id: string }>('news/refresh', json({ initial_load: true, idempotency_key: crypto.randomUUID() }))); 
  return <Shell title="ППР Intelligence Hub" hint="Обзор новостей рынка, конкурентов и законодательства для сотрудников ППР.">
    <div className="top-actions"><form onSubmit={event => { event.preventDefault(); router.push(`/search?${params(event.currentTarget)}`); }}>
      <label>Умный поиск<input name="q" type="search" required maxLength={300} placeholder="Что влияет на расходы автопарка?" /></label><button>Найти</button>
    </form><form onSubmit={event => { event.preventDefault(); router.push(`/digests?${params(event.currentTarget)}`); }}>
      <label>Период<select name="period"><option value="7">Последние 7 дней</option><option value="30">Последние 30 дней</option></select></label><button>Сформировать дайджест</button>
    </form></div>
    <Result state={news}>{data => <><div className="topic-grid">{Object.entries(topics).map(([key, label]) => {
      const Icon = icons[key as keyof typeof icons];
      return <Link href={`/news?topic=${key}`} className="topic-card" key={key}><Icon aria-hidden size={22}/><strong>{label}</strong><span>{data.counts[key] ?? 0} событий</span></Link>;
    })}</div><div className="split"><section><h2>Последние события</h2><EventList events={data.items} /></section>
      <aside><h2>Важные новости</h2><EventList events={data.items.filter(item => item.important)} empty="Нет событий с двумя независимыми подтверждениями в учебном наборе." /></aside></div></>}</Result>
    <Result state={status}>{data => <p className="meta">Последнее обновление: {data.last_refresh ? new Date(data.last_refresh.at).toLocaleString('ru-RU', { timeZone: 'Europe/Moscow' }) : 'не запускалось'}</p>}</Result>
    <button disabled={refresh.busy} onClick={refresh.run}>Обновить учебные новости</button>{refresh.error && <p role="alert">{refresh.error}</p>}
    {refresh.result && <JobPanel id={refresh.result.job_id} onDone={() => { news.retry(); status.retry(); }} />}
  </Shell>;
}
