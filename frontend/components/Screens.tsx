'use client';

import Link from 'next/link';
import { useState, type FormEvent } from 'react';
import { api, json, type Digest, type EventRecord, type News, type Source, type Status } from '../services/api';
import { EventList, Result, Shell, TopicOptions, params, topicName, topics, useEndpoint } from './common';
import { JobPanel, useAction } from './jobs';
import { Admin } from './Admin';
import { sections } from '../services/routes';

function Period({ from, to }: { from?: string; to?: string }) {
  return <><label>Дата с<input type="date" name="from" defaultValue={from} /></label><label>Дата по<input type="date" name="to" defaultValue={to} /></label></>;
}

function NewsScreen({ initial, archive = false }: { initial: Record<string, string>; archive?: boolean }) {
  const [filters, setFilters] = useState(new URLSearchParams(initial).toString());
  const [page, setPage] = useState(1);
  const [reset, setReset] = useState(0);
  const data = useEndpoint<News>(`news?${filters}&archive=${archive}&page=${page}&page_size=10`);
  return <><form key={reset} className="filter-grid" onSubmit={event => { event.preventDefault(); setFilters(params(event.currentTarget).toString()); setPage(1); }}>
    <label>Поиск<input type="search" name="q" defaultValue={reset ? '' : initial.q} maxLength={300} /></label>
    <label>Тема<select name="topic" defaultValue={reset ? '' : initial.topic}><option value="">Все темы</option><TopicOptions /></select></label>
    <Period /><label>Источник<input name="source" maxLength={200} /></label>
    <label>Продукт<select name="product"><option value="">Все продукты</option><option value="fuel-cards">Топливные карты</option><option value="fleet">Сервисы автопарка</option><option value="ppr-pay">PPR Pay</option></select></label>
    <label>Важность<select name="importance"><option value="">Любая</option><option value="high">Высокая</option><option value="medium">Средняя</option><option value="low">Низкая</option></select></label>
    <label>Сортировка<select name="sort"><option value="date">По дате</option><option value="importance">По важности</option></select></label>
    <div className="buttons"><button>Применить</button><button className="secondary" type="button" onClick={() => { setReset(value => value + 1); setFilters(''); setPage(1); }}>Сбросить</button></div>
  </form><Result state={data}>{value => <><p className="meta">Найдено: {value.total}. Покрытие текущего набора ограничено.</p><EventList events={value.items} />
    {value.total > 10 && <div className="buttons"><button disabled={page === 1} onClick={() => setPage(page - 1)}>Назад</button><span>Страница {page}</span><button disabled={page * 10 >= value.total} onClick={() => setPage(page + 1)}>Далее</button></div>}</>}</Result></>;
}

function SearchScreen({ initial }: { initial: Record<string, string> }) {
  const [request, setRequest] = useState<URLSearchParams>();
  const result = useAction(async () => request && api<{ items: EventRecord[]; coverage: string; warning?: string; job_id?: string }>('search', json({
    query: request.get('q'), date_from: request.get('from'), date_to: request.get('to'), topics: request.getAll('topic'), allow_web: request.has('web'),
  })));
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setRequest(params(event.currentTarget));
  }
  return <><form className="filter-grid" onSubmit={submit}><label>Запрос<input name="q" type="search" required maxLength={300} defaultValue={initial.q} /></label><Period />
    <label>Тема<select name="topic"><option value="">Все темы</option><TopicOptions /></select></label>
    <label className="check"><input name="web" type="checkbox" /> Разрешить дополнительный поиск по учебным данным</label><button>Подготовить поиск</button></form>
    {request && <div className="buttons"><span>Запрос: {request.get('q')}</span><button disabled={result.busy} onClick={result.run}>Искать</button></div>}
    {result.error && <p role="alert">{result.error}</p>}{result.result && <><p className="hint">{result.result.warning ?? 'Покрытие сохранённого архива ограничено.'}</p><EventList events={result.result.items} />
    {result.result.job_id && <JobPanel key={result.result.job_id} id={result.result.job_id} />}</>}</>;
}

function Digests({ initial }: { initial: Record<string, string> }) {
  const status = useEndpoint<Status>('status');
  return <Result state={status}>{value => <DigestForm maxDate={value.today} period={Number(initial.period) === 30 ? 30 : 7} />}</Result>;
}

function DigestForm({ maxDate, period }: { maxDate: string; period: number }) {
  const start = new Date(`${maxDate}T12:00:00Z`);
  start.setUTCDate(start.getUTCDate() - period + 1);
  const [form, setForm] = useState<URLSearchParams>();
  const task = useAction(async () => form && api<{ job_id: string }>('digests', json({ date_from: form.get('from'), date_to: form.get('to'),
    topics: form.getAll('topic'), max_events: Number(form.get('count')), detail: form.get('detail'), formats: form.getAll('format'), allow_web: false })));
  return <><form className="filter-grid" onSubmit={event => { event.preventDefault(); setForm(params(event.currentTarget)); }}>
    <Period from={start.toISOString().slice(0, 10)} to={maxDate} />
    <label>Число событий<select name="count" defaultValue="10">{[5,10,15,20].map(count => <option key={count}>{count}</option>)}</select></label>
    <label>Объем<select name="detail" defaultValue="standard"><option value="brief">Краткий</option><option value="standard">Стандартный</option><option value="detailed">Подробный</option></select></label>
    <fieldset><legend>Темы</legend>{Object.entries(topics).map(([key, label]) => <label className="check" key={key}><input name="topic" value={key} type="checkbox" defaultChecked />{label}</label>)}</fieldset>
    <fieldset><legend>Форматы</legend>{['html','pptx'].map(value => <label className="check" key={value}><input name="format" value={value} type="checkbox" defaultChecked />{value.toUpperCase()}</label>)}</fieldset>
    <button>Проверить параметры</button></form>
    {form && <div className="buttons"><span>{form.get('from')} — {form.get('to')}</span><button disabled={task.busy} onClick={task.run}>Сформировать дайджест</button></div>}
    {task.error && <p role="alert">{task.error}</p>}{task.result && <JobPanel key={task.result.job_id} id={task.result.job_id} />}</>;
}

function Sources() {
  const source = useEndpoint<{ items: Source[] }>('sources');
  const [filter, setFilter] = useState('');
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setAdding(true); setError(''); setNotice('');
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    try { const added = await api<Source>('sources', json(values)); setNotice(`Источник «${added.name}» добавлен. ${added.access_policy}`); form.reset(); source.retry(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Не удалось добавить источник.'); }
    finally { setAdding(false); }
  }
  return <><form className="filter-grid" onSubmit={add}><label>Название<input name="name" required maxLength={150}/></label><label>Адрес раздела<input name="section_url" type="url" required maxLength={2048}/></label><label>Тема<select name="topic"><TopicOptions /></select></label><button disabled={adding}>Добавить источник</button></form>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    <label>Фильтр по теме<select value={filter} onChange={event => setFilter(event.target.value)}><option value="">Все темы</option><TopicOptions /></select></label>
    <Result state={source}>{value => { const items = value.items.filter(item => !filter || item.topic === filter); return items.length ?
      <div className="table-wrap"><table><thead><tr><th>Источник</th><th>Тема</th><th>Статус и условия</th></tr></thead><tbody>{items.map(item => <tr key={item.id}>
        <td data-label="Источник">{item.name}<br />{item.section_url.startsWith('https://') || item.section_url.startsWith('http://') ? <a href={item.section_url} rel="noreferrer">Адрес</a> : <span className="meta">Локальная публикация</span>}</td>
        <td data-label="Тема">{topicName(item.topic)}</td><td data-label="Статус и условия">{item.enabled ? 'Включен' : 'Отключен'} · {item.access_policy}</td></tr>)}</tbody></table></div> : <p>Источников по фильтру нет.</p>; }}</Result></>;
}

function TopicFeed({ section }: { section: string }) {
  const [dates, setDates] = useState(new URLSearchParams());
  const state = useEndpoint<{ items: EventRecord[] }>(section);
  const calendar = section === 'calendar';
  const dateType = (value: string) => ({ effective: 'Вступление в силу', publication: 'Опубликование', proposal: 'Проект', adopted: 'Принятие' })[value] ?? 'Нет данных';
  return <><form className="filter-grid" onSubmit={event => { event.preventDefault(); setDates(params(event.currentTarget)); }}><Period/><button>Применить</button></form>
    <Result state={state}>{value => {
      const items = value.items.filter(item => { const day = calendar ? item.calendar?.date : item.publication_date;
        return day && (!dates.get('from') || day >= dates.get('from')!) && (!dates.get('to') || day <= dates.get('to')!); });
      return items.length ? <div className="table-wrap"><table><thead><tr><th>Дата</th><th>Событие</th><th>{calendar ? 'Тип и статус' : 'Условия и сопоставимость'}</th><th>Подтверждение</th></tr></thead><tbody>
        {items.map(item => <tr key={item.id}><td data-label="Дата">{calendar ? item.calendar?.date : item.publication_date}</td><td data-label="Событие"><Link href={`/news/${item.id}`}>{item.title}</Link></td>
          <td data-label={calendar ? 'Тип и статус' : 'Условия и сопоставимость'}>{calendar ? <>{dateType(item.calendar!.date_type)} · {item.calendar!.law_status === 'published' ? 'Опубликовано' : 'Статус неизвестен'}</> :
            <>{item.comparison?.confirmed ?? 'Нет данных.'}<br/>Тариф: {item.comparison?.tariff ?? 'неизвестен'} · Покрытие: {item.comparison?.coverage ?? 'неизвестно'}</>}</td>
          <td data-label="Подтверждение">{item.evidence.map(entry => <p key={entry.id}><a href={entry.url}>{entry.name}</a> · {entry.date}</p>)}</td></tr>)}
      </tbody></table></div> : <p>По выбранным датам подтверждённых событий нет.</p>;
    }}</Result></>;
}

function Archive({ initial }: { initial: Record<string, string> }) {
  const [tab, setTab] = useState('digests');
  const [query, setQuery] = useState('');
  const versions = useEndpoint<{ items: Digest[] }>(tab === 'digests' ? `digests?${query}` : null);
  return <><div className="buttons"><button aria-pressed={tab === 'digests'} onClick={() => setTab('digests')}>Выпуски</button><button aria-pressed={tab === 'news'} onClick={() => setTab('news')}>События</button></div>
    {tab === 'news' ? <NewsScreen initial={initial} archive /> : <><form className="filter-grid" onSubmit={event => { event.preventDefault(); setQuery(params(event.currentTarget).toString()); }}><Period /><label>Тема<select name="topic"><option value="">Все темы</option><TopicOptions /></select></label><button>Применить</button></form>
    <Result state={versions}>{value => value.items.length ? value.items.map(item => <article key={item.id}><h3><Link href={`/archive/${item.id}`}>{item.date_from} — {item.date_to}</Link></h3><p>Версия {item.version}</p></article>) : <p>Выпусков пока нет.</p>}</Result></>}</>;
}

export function Screen({ section, initial }: { section: string; initial: Record<string, string> }) {
  if (section === 'admin') return <Admin />;
  return <Shell title={sections[section]}>{section === 'news' ? <NewsScreen initial={initial} /> : section === 'search' ? <SearchScreen initial={initial} /> :
    section === 'digests' ? <Digests initial={initial} /> : section === 'archive' ? <Archive initial={initial} /> : section === 'sources' ? <Sources /> : <TopicFeed section={section} />}</Shell>;
}

function EventDetail({ id }: { id: string }) {
  const state = useEndpoint<EventRecord>(`news/${encodeURIComponent(id)}`);
  const versions = useEndpoint<{ items: EventRecord[] }>(`news/${encodeURIComponent(id)}/versions`);
  return <Result state={state}>{event => <><p className="meta">{topicName(event.topic)} · <time>{event.publication_date}</time> · Версия {event.version} · {event.score}/100</p><h2>{event.title}</h2><p>{event.summary}</p>
    <h2>Факты и источники</h2><ul>{event.evidence.map(item => <li key={item.id}><a href={item.url}>{item.name}</a> · {item.date}. {item.claim}</li>)}</ul>
    <h2>Аналитика</h2><dl>{([['causes','Причины и контекст'],['impact_ppr','Влияние на ППР'],['impact_clients','Влияние на клиентов'],['risks','Риски'],['opportunities','Возможности'],['consequences','Последствия'],['recommendations','Практические рекомендации'],['assumptions','Предположения'],['limitations','Ограничения']] as const).map(([key,label]) => <div key={key}><dt>{label}</dt><dd>{event.analysis[key] ?? 'Недостаточно данных в публикации.'}</dd></div>)}</dl>
    <details><summary>История версий</summary><Result state={versions}>{value => <ul>{value.items.map(item => <li key={item.version}>Версия {item.version} · {item.title} · {item.summary}</li>)}</ul>}</Result></details></>}</Result>;
}

function DigestDetail({ id }: { id: string }) {
  const state = useEndpoint<Digest>(`digests/${encodeURIComponent(id)}`);
  const task = useAction(() => api<{ job_id: string }>(`digests/${encodeURIComponent(id)}/export`, json({ formats: ['html','pptx'] })));
  return <Result state={state}>{value => <><p>{value.date_from} — {value.date_to}. Версия {value.version}.</p><div className="buttons">{value.formats.map(format => <a key={format} href={`/api/digests/${value.id}/files/${format}`}>Скачать {format.toUpperCase()}</a>)}
    <button disabled={task.busy} onClick={task.run}>Собрать оба формата</button></div>{task.error && <p role="alert">{task.error}</p>}{task.result && <JobPanel id={task.result.job_id} onDone={state.retry} />}
    {value.overall_analysis && <><h2>Общая аналитика</h2><dl><dt>Тенденции</dt><dd>{value.overall_analysis.trends}</dd><dt>Взаимосвязи</dt><dd>{value.overall_analysis.relationships}</dd><dt>Стратегические выводы для ППР</dt><dd>{value.overall_analysis.strategic_conclusions}</dd><dt>Рекомендации</dt><dd>{value.overall_analysis.recommendations}</dd></dl></>}<h2>События выпуска</h2><EventList events={value.events ?? []} /></>}</Result>;
}

export function Detail({ section, id }: { section: string; id: string }) {
  return <Shell title={section === 'news' ? 'Аналитика события' : 'Выпуск дайджеста'}><Link href={section === 'news' ? '/news' : '/archive'}>К списку</Link>{section === 'news' ? <EventDetail id={id} /> : <DigestDetail id={id} />}</Shell>;
}
