'use client';

import Link from 'next/link';
import { useState } from 'react';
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
  const [selectedMode, setSelectedMode] = useState<'DEMO'|'LIVE'>();
  const [confirmPaid, setConfirmPaid] = useState(false);
  const [periodOpen, setPeriodOpen] = useState(false);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const mode = selectedMode ?? status.data?.mode ?? 'DEMO';
  const blocked = mode === 'LIVE' && (!status.data?.paid_enabled || !confirmPaid);
  const rangeRefresh = useAction(() => api<{ job_id: string }>('news/refresh', json({ date_from: from, date_to: to || from, mode, confirm_paid: confirmPaid, idempotency_key: crypto.randomUUID() })).then(result => { setConfirmPaid(false); return result; }));
  const refresh = useAction(() => api<{ job_id: string }>('news/refresh', json({ initial_load: true, mode, confirm_paid: confirmPaid, idempotency_key: crypto.randomUUID() })).then(result => { setConfirmPaid(false); return result; })); 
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
      <aside><h2>Важные новости</h2><EventList events={data.items.filter(item => item.important)} empty="Нет событий с двумя независимыми подтверждениями ." /></aside></div></>}</Result>
    <Result state={status}>{data => <p className="meta">Последнее обновление: {data.last_refresh ? new Date(data.last_refresh.at).toLocaleString('ru-RU', { timeZone: 'Europe/Moscow' }) : 'не запускалось'}</p>}</Result>
    <div className="filter-grid"><label>Режим сбора<select value={mode} onChange={event => { setSelectedMode(event.target.value as 'DEMO'|'LIVE'); setConfirmPaid(false); }}><option value="DEMO">DEMO — без платных запросов</option><option value="LIVE">DeepSeek — платный ручной сбор</option></select></label>
    {mode === 'LIVE' ? <label className="check"><input type="checkbox" checked={confirmPaid} onChange={event => setConfirmPaid(event.target.checked)}/> Подтверждаю платный сбор. Лимит одного запуска — до ${(status.data?.run_budget_usd ?? 0.50).toFixed(2)}, максимум {status.data?.max_publications_per_run ?? 30} новых публикаций; полное покрытие не гарантируется.</label> : <p className="meta">DEMO проверяет учебный сбор без расходов. Сохранённые LIVE-публикации не заменяются учебными.</p>}
    {mode === 'LIVE' && !status.data?.paid_enabled && <p role="status">Платный сбор недоступен: проверьте подключение ключа, очередь и остаток лимита.</p>}
    <button disabled={refresh.busy || rangeRefresh.busy || blocked} onClick={refresh.run}>Полное обновление</button>
    <button className="secondary" onClick={() => setPeriodOpen(value => !value)} aria-expanded={periodOpen}>Обновление за период</button></div>
    {periodOpen && <form className="filter-grid" onSubmit={event => { event.preventDefault(); void rangeRefresh.run(); }}>
      <label>Дата начала<input type="date" value={from} max={status.data?.today} onChange={event => setFrom(event.target.value)} required/></label>
      <label>Дата окончания (необязательно)<input type="date" value={to} min={from} max={status.data?.today} onChange={event => setTo(event.target.value)}/></label>
      <p className="meta">Без даты окончания будет проверен один выбранный день. Все четыре направления входят в сбор.</p>
      <button disabled={refresh.busy || rangeRefresh.busy || blocked}>Запустить обновление за период</button></form>}
    {rangeRefresh.error && <p role="alert">{rangeRefresh.error}</p>}
    {rangeRefresh.result && <JobPanel id={rangeRefresh.result.job_id} onDone={() => { news.retry(); status.retry(); }} />}{refresh.error && <p role="alert">{refresh.error}</p>}
    {refresh.result && <JobPanel id={refresh.result.job_id} onDone={() => { news.retry(); status.retry(); }} />}
  </Shell>;
}
