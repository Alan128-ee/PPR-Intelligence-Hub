'use client';

import Link from 'next/link';
import { useState } from 'react';
import { ArrowRight, Building2, Fuel, Scale, UsersRound } from 'lucide-react';
import { api, json, type EventRecord, type News, type Status } from '../services/api';
import { Result, topicName, topics, useEndpoint } from './common';
import { JobPanel, useAction } from './jobs';

const icons = { company: Building2, fuel: Fuel, competitors: UsersRound, law: Scale };
const topicDescriptions = { company: 'Новости компании', fuel: 'Цены и тенденции', competitors: 'Продукты и сервисы', law: 'Регулирование отрасли' };

function Score({ value }: { value: number }) { return <span className="dashboard-score">{value}/100</span>; }

function NewsCard({ item }: { item: EventRecord }) {
  return <article className="dashboard-news-card"><div className="dashboard-news-meta"><span>{item.publication_date}</span><span>·</span><span>{topicName(item.topic)}</span><Score value={item.score} /></div>
    <h3><Link href={`/news/${item.id}`}>{item.title}</Link></h3><p>{item.summary}</p></article>;
}

function ImportantCard({ item }: { item: EventRecord }) {
  return <article className="dashboard-important-card"><div className="dashboard-news-meta"><span>{item.publication_date}</span><span>·</span><span>{topicName(item.topic)}</span><Score value={item.score} /></div>
    <h3><Link href={`/news/${item.id}`}>{item.title}</Link></h3><p>{item.summary}</p>
    <Link className="dashboard-read-link" href={`/news/${item.id}`}>Читать новость <ArrowRight aria-hidden size={15} /></Link></article>;
}

export function Dashboard() {
  const news = useEndpoint<News>('news?page_size=5');
  const status = useEndpoint<Status>('status');
  const [selectedMode, setSelectedMode] = useState<'DEMO'|'LIVE'>();
  const [confirmPaid, setConfirmPaid] = useState(false);
  const [periodOpen, setPeriodOpen] = useState(false);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const mode = selectedMode ?? status.data?.mode ?? 'DEMO';
  const blocked = mode === 'LIVE' && (!status.data?.paid_enabled || !confirmPaid);
  const rangeRefresh = useAction(() => api<{ job_id: string }>('news/refresh', json({ date_from: from, date_to: to || from, mode, confirm_paid: confirmPaid, idempotency_key: crypto.randomUUID() })).then(result => { setConfirmPaid(false); return result; }));
  const refresh = useAction(() => api<{ job_id: string }>('news/refresh', json({ initial_load: true, mode, confirm_paid: confirmPaid, idempotency_key: crypto.randomUUID() })).then(result => { setConfirmPaid(false); return result; }));
  const refreshData = () => { news.retry(); status.retry(); };

  return <main id="main" tabIndex={-1} className="dashboard-page">
    <section className="dashboard-hero" aria-labelledby="dashboard-title"><p className="dashboard-eyebrow">РЫНОЧНАЯ АНАЛИТИКА</p>
      <h1 id="dashboard-title">ППР Intelligence Hub</h1><p className="dashboard-lead">Обзор новостей рынка, конкурентов и законодательства для сотрудников ППР</p>
      <div className="dashboard-refresh-row"><label className="dashboard-mode">Режим сбора<select value={mode} onChange={event => { setSelectedMode(event.target.value as 'DEMO'|'LIVE'); setConfirmPaid(false); }}><option value="DEMO">DEMO — без платных запросов</option><option value="LIVE">DeepSeek — платный ручной сбор</option></select></label>
        <button disabled={refresh.busy || rangeRefresh.busy || blocked} onClick={refresh.run}>Полное обновление</button>
        <button disabled={refresh.busy || rangeRefresh.busy} onClick={() => setPeriodOpen(value => !value)} aria-expanded={periodOpen}>Обновление за период</button></div>
      {periodOpen && <form className="dashboard-period-form" onSubmit={event => { event.preventDefault(); void rangeRefresh.run(); }}><label>Дата начала<input aria-label="Дата начала обновления" type="date" value={from} max={status.data?.today} onChange={event => setFrom(event.target.value)} required /></label>
        <label>Дата окончания<input aria-label="Дата окончания обновления" type="date" value={to} min={from} max={status.data?.today} onChange={event => setTo(event.target.value)} /></label><button disabled={refresh.busy || rangeRefresh.busy || blocked}>Запустить обновление</button></form>}
      {mode === 'LIVE' && <div className="dashboard-paid-confirmation"><label><input type="checkbox" checked={confirmPaid} onChange={event => setConfirmPaid(event.target.checked)} /> Подтверждаю платный сбор. Лимит запуска — до ${(status.data?.run_budget_usd ?? 0.50).toFixed(2)}, максимум {status.data?.max_publications_per_run ?? 30} публикаций.</label>
        {!status.data?.paid_enabled && <p role="status">Платный сбор недоступен: проверьте подключение ключа, очередь и остаток лимита.</p>}</div>}
      {(refresh.error || rangeRefresh.error) && <p className="dashboard-action-error" role="alert">{refresh.error ?? rangeRefresh.error}</p>}
    </section>
    {(refresh.result || rangeRefresh.result) && <section className="dashboard-job" aria-label="Состояние обновления">{refresh.result && <JobPanel id={refresh.result.job_id} onDone={refreshData} />}{rangeRefresh.result && <JobPanel id={rangeRefresh.result.job_id} onDone={refreshData} />}</section>}
    <Result state={news}>{data => { const important = data.items.find(item => item.important); return <>
      <section className="dashboard-topics" aria-label="Темы новостей">{Object.entries(topics).map(([key, label]) => { const Icon = icons[key as keyof typeof icons]; return <Link href={`/news?topic=${key}`} className="dashboard-topic-card" key={key}><span className="dashboard-topic-title">{label}</span><span className="dashboard-topic-icon"><Icon aria-hidden size={22} strokeWidth={1.5} /></span><strong>{data.counts[key] ?? 0}</strong><span className="dashboard-topic-description">{topicDescriptions[key as keyof typeof topicDescriptions]}</span></Link>; })}</section>
      <div className="dashboard-content-grid"><section className="dashboard-latest"><div className="dashboard-section-heading"><h2>Последние события</h2><Link href="/news">Все новости <ArrowRight aria-hidden size={15} /></Link></div><div className="dashboard-news-list">{data.items.length ? data.items.slice(0, 3).map(item => <NewsCard item={item} key={item.id} />) : <p>За выбранный период событий нет.</p>}</div></section>
        <aside className="dashboard-important"><h2>Важные новости</h2>{important ? <ImportantCard item={important} /> : <p>Нет событий с двумя независимыми подтверждениями.</p>}</aside></div></>; }}</Result>
    <footer className="dashboard-footer"><Result state={status}>{data => <span>Последнее обновление: {data.last_refresh ? new Date(data.last_refresh.at).toLocaleString('ru-RU', { timeZone: 'Europe/Moscow' }) : 'не запускалось'}</span>}</Result><span>Внутренний сервис · Только для сотрудников ППР</span></footer>
  </main>;
}
