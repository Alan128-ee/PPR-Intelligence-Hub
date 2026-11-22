'use client';

import { useState, type FormEvent } from 'react';
import { api, json, type Source } from '../services/api';
import { Result, Shell, useEndpoint } from './common';
import { JobPanel, useAction } from './jobs';

type Identity = { csrf: string };
type Provider = { id: string; endpoint: string; model: string; advanced_model: string | null; secret_mask: string | null };
type Prompt = { name: string; active: number; versions: { version: number; content: string }[] };
type UploadList = { items: { id?: string; hash?: string; name: string; classification?: string }[]; active?: { hash: string } };
const tabs = { settings: 'Режим и бюджет', live: 'LIVE-проверка', providers: 'ИИ и поиск', sources: 'Источники', prompts: 'Промпты', documents: 'База знаний', templates: 'Шаблоны', backups: 'Копии', logs: 'Журнал' };
type Tab = keyof typeof tabs;

export function Admin({ loginOnly }: { loginOnly?: boolean }) {
  const session = useEndpoint<Identity>('admin/me');
  const setup = useEndpoint<{ configured: boolean }>('admin/setup-status');
  const [identity, setIdentity] = useState<Identity | null>();
  const [tab, setTab] = useState<Tab>('settings');
  const [message, setMessage] = useState('');
  const [working, setWorking] = useState(false);
  const auth = identity === undefined ? session.data : identity;
  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setMessage(''); setWorking(true);
    try { setIdentity(await api<Identity>('admin/login', json(Object.fromEntries(new FormData(event.currentTarget))))); }
    catch (failure) { setMessage(String(failure instanceof Error ? failure.message : failure)); }
    finally { setWorking(false); }
  }
  const logout = useAction(async () => {
    if (!auth) return;
    await api('admin/logout', json({}, 'POST', { 'X-CSRF-Token': auth.csrf }));
    setIdentity(null);
  });
  return <Shell title={loginOnly && !auth ? 'Вход администратора' : 'Администрирование'}>
    {auth ? <><div className="buttons"><button className="secondary" disabled={logout.busy} onClick={logout.run}>Выйти</button>{logout.error && <span role="alert">{logout.error}</span>}</div>
      <nav className="buttons" aria-label="Настройки">{Object.entries(tabs).map(([key, label]) => <button className={tab === key ? '' : 'secondary'} key={key} aria-pressed={tab === key} onClick={() => setTab(key as Tab)}>{label}</button>)}</nav>
      <Panel key={tab} tab={tab} csrf={auth.csrf} /></> : <Result state={setup}>{value => value.configured ?
        <form className="filter-grid" onSubmit={login}><label>Логин<input name="login" autoComplete="username" required maxLength={64}/></label>
          <label>Пароль<input name="password" type="password" autoComplete="current-password" required maxLength={128}/></label><button disabled={working}>Войти</button>
          {message && <p role="alert">{message}</p>}</form> : <p>Первый вход: задайте пароль локальной командой <code>docker compose exec backend python -m backend.admin_auth</code>. Для запуска без Docker: <code>python -m backend.admin_auth</code>.</p>}</Result>}
  </Shell>;
}

function Panel({ tab, csrf }: { tab: Tab; csrf: string }) {
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState('');
  const [preview, setPreview] = useState<Source[] | null>(null);
  const [liveQuery, setLiveQuery] = useState('');
  const headers = { 'X-CSRF-Token': csrf };
  const data = useEndpoint<unknown>(tab === 'sources' ? 'sources' : `admin/${tab}`);
  async function mutate(path: string, input: RequestInit, refresh = true) {
    setBusy(true); setNotice(''); setError('');
    try {
      const result = await api<{ job_id?: string; items?: Source[] }>(`admin/${path}`, input);
      if (result.job_id) setJob(result.job_id); else setNotice(refresh ? 'Сохранено.' : 'Предпросмотр готов.');
      if (refresh) data.retry();
      return result;
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Не удалось выполнить операцию.');
    } finally { setBusy(false); }
  }
  function submit(event: FormEvent<HTMLFormElement>, action: (data: FormData) => void) {
    event.preventDefault(); action(new FormData(event.currentTarget));
  }
  return <section><h2>{tabs[tab]}</h2>{notice && <p role="status">{notice}</p>}{error && <p role="alert">{error}</p>}
    {job && <JobPanel key={job} id={job} onDone={data.retry} admin csrf={csrf} />}
    <Result state={data}>{value => {
      if (tab === 'settings') {
        const setting = value as { budget_rub: number; schedule_enabled: boolean; active_provider: string };
        return <form className="filter-grid" onSubmit={event => submit(event, form => void mutate('settings', json({ budget_rub: Number(form.get('budget')),
          schedule_enabled: form.has('schedule'), active_provider: form.get('provider') }, 'PATCH', headers)))}>
          <p>Ручной сбор запускается на главной с подтверждением расхода. Расписание выключено. Расходы — во вкладке «LIVE-проверка».</p>
          <label>Бюджет в месяц, ₽<input name="budget" type="number" min="1" max="1000000" defaultValue={setting.budget_rub} required /></label>
          <label>Провайдер<select name="provider" defaultValue={setting.active_provider}><option value="deepseek">DeepSeek</option><option value="custom">Совместимый</option></select></label>
          <label className="check"><input type="checkbox" name="schedule" checked={false} disabled readOnly/> Автообновление отключено владельцем</label>
          <button disabled={busy}>Сохранить</button>
          <button type="button" className="secondary" disabled={busy} onClick={() => void mutate('manual-access', json({ enabled: true }, 'PATCH', headers))}>Разрешить ручной платный сбор</button>
          <button type="button" className="secondary" disabled={busy} onClick={() => void mutate('manual-access', json({ enabled: false }, 'PATCH', headers))}>Запретить ручной платный сбор</button>
        </form>;
      }
      if (tab === 'providers') {
        const { items } = value as { items: Provider[] };
        return <><p>Секреты скрыты. Подключение отключено до разрешения LIVE.</p>
          {['deepseek', 'custom'].map(id => { const provider = items.find(entry => entry.id === id); return <article key={id}><h3>{id === 'deepseek' ? 'DeepSeek' : 'Совместимый API'}</h3>
            <form className="filter-grid" onSubmit={event => {
              const element = event.currentTarget;
              submit(event, form => { const payload = { endpoint: form.get('endpoint'), model: form.get('model'),
                advanced_model: form.get('advanced') || null, secret: form.get('secret') || null, confirm_host: form.has('confirm') };
                const input = element.elements.namedItem('secret') as HTMLInputElement;
                input.value = '';
                void mutate(`providers/${id}`, json(payload, 'PATCH', headers));
              });
            }}>
              <label>Адрес HTTPS<input name="endpoint" type="url" defaultValue={provider?.endpoint} required /></label>
              <label>Основная модель<input name="model" defaultValue={provider?.model} maxLength={100} required /></label>
              <label>Модель для сложного анализа<input name="advanced" defaultValue={provider?.advanced_model ?? ''} maxLength={100} /></label>
              <label>Секрет<input name="secret" type="password" placeholder={provider?.secret_mask ?? 'Не задан'} autoComplete="off" /></label>
              <label className="check"><input type="checkbox" name="confirm" /> Подтверждаю новый хост</label><button disabled={busy}>Сохранить</button>
            </form>{provider?.secret_mask && <button className="secondary" disabled={busy} onClick={() => void mutate(`providers/${id}`, { method: 'DELETE', headers })}>Сбросить настройки провайдера</button>}</article>; })}
          <button className="secondary" disabled={busy} onClick={() => void mutate('ai/test', json({}, 'POST', headers), false)}>Проверить подключение</button></>;
      }
      if (tab === 'live') {
        const result = value as { upper_cost_usd: number; budget_usd: number; manual_run_budget_usd: number; sealed: boolean;
          calls: { id: string; kind: string; status: string; upper_cost_usd: number; diagnostic?: { endpoint: string; http_status: number | null; exception_type: string; category: string; attempt: number; retry_safe: boolean } }[];
          news: { id: string; title: string; summary: string; publication_date: string; score: number; status: string; evidence: { url: string; name: string }[] }[];
          exports: { period: string; html: string; pptx: string }[]; acceptance?: { trials: number; stable_selection: boolean; minimum_published_recall: number; scope: string; score_calibration: string } | null };
        return <><p>LIVE отделён от DEMO. Автообновление выключено. Пользователи с общим паролем сайта могут подтвердить ручной платный сбор на главной; общий лимит сохраняется.</p>
          <p>Лимит ручного запуска: ${result.manual_run_budget_usd.toFixed(2)}. Накопленный расход: ${result.upper_cost_usd.toFixed(6)}. {result.sealed ? 'Операторский пилот закрыт. Ручной LIVE требует отдельного подтверждения; неопределённые вызовы не повторяются, их резерв сохранён.' : 'Выполняется подтверждённый ручной сбор.'}</p>
          <p>Запросов в журнале: {result.calls.length}. Это ограниченная выборка, полнота не подтверждена.</p>
          {result.calls.filter(call => call.diagnostic).map(call => <p key={call.id}>Диагностика {call.kind}: {call.diagnostic?.category}; HTTP {call.diagnostic?.http_status ?? 'ответ не получен'}; {call.diagnostic?.exception_type}; попытка {call.diagnostic?.attempt}. Повтор {call.diagnostic?.retry_safe ? 'безопасен до отправки' : 'запрещён при неизвестном исходе'}.</p>)}
          {result.acceptance && <p>Контрольных прогонов: {result.acceptance.trials}. Отбор {result.acceptance.stable_selection ? 'совпадает' : 'различается'}. Полнота опубликованных событий в эталоне: {Math.round(result.acceptance.minimum_published_recall * 100)}%. {result.acceptance.scope} {result.acceptance.score_calibration}</p>}
          {result.exports.map(item => <p key={item.period}>{item.period}: <a href={`/api/admin/live/files/${item.html}/html`}>HTML</a> · <a href={`/api/admin/live/files/${item.pptx}/pptx`}>PPTX</a></p>)}
          <label>Поиск в LIVE-архиве<input value={liveQuery} onChange={event => setLiveQuery(event.target.value)} maxLength={150} placeholder="Без внешних запросов" /></label>
          {result.news.filter(item => (item.title+' '+item.summary).toLocaleLowerCase('ru-RU').includes(liveQuery.toLocaleLowerCase('ru-RU'))).map(item => <article key={item.id}><h3>{item.title}</h3><small>LIVE · {item.publication_date} · {item.score}/100 · {item.status === 'filtered' ? 'Исключено из выпуска: оценка ниже 40' : 'Допущено в выпуск'}</small><p>{item.summary}</p>{item.evidence.map(source => <p key={source.url}><a href={source.url} target="_blank" rel="noopener noreferrer">{source.name}</a></p>)}</article>)}
          {!result.news.some(item => (item.title+' '+item.summary).toLocaleLowerCase('ru-RU').includes(liveQuery.toLocaleLowerCase('ru-RU'))) && <p>За выбранный запрос подтверждённых данных нет. Внешний поиск автоматически не запускается.</p>}</>;
      }
      if (tab === 'sources') {
        const { items } = value as { items: Source[] };
        return <><form className="filter-grid" onSubmit={event => { const mode = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value');
          submit(event, async form => { const result = await mutate('sources/import', json({ format: form.get('format'), content: form.get('content'), preview: mode !== 'confirm' }, 'POST', headers), mode === 'confirm');
            if (result) setPreview(result.items ?? null); }); }}>
          <label>Формат импорта<select name="format"><option value="json">JSON</option><option value="csv">CSV</option></select></label><label>Каталог<textarea name="content" required rows={4} maxLength={100000} placeholder="name, section_url, topic, kind"/></label>
          <button disabled={busy} value="preview">Проверить</button><button disabled={busy} value="confirm">Импортировать</button></form>
          {preview && <p role="status">Уникальных записей: {preview.length}. {preview.map(item => item.name).join(', ')}</p>}
          {items.map(item => <form key={item.id} className="filter-grid" onSubmit={event => submit(event, form => void mutate(`sources/${item.id}`, json({ trust: Number(form.get('trust')), enabled: form.has('enabled') }, 'PATCH', headers)))}>
            <strong>{item.name}</strong><label>Доверие<input name="trust" type="number" min="0" max="3" defaultValue={item.trust} /></label>
            <label className="check"><input name="enabled" type="checkbox" defaultChecked={item.enabled} disabled={item.status !== 'fixture'}/> Включен</label><button disabled={busy}>Сохранить</button></form>)}</>;
      }
      if (tab === 'prompts') return <>{(value as { items: Prompt[] }).items.map(item => <article key={item.name}><h3>{item.name} · v{item.active}</h3>
        <form className="filter-grid" onSubmit={event => submit(event, form => void mutate(`prompts/${item.name}`, json({ content: form.get('content') }, 'PATCH', headers)))}>
          <label>Текст<textarea name="content" defaultValue={item.versions.find(version => version.version === item.active)?.content} rows={6} minLength={20} maxLength={12000}/></label><button disabled={busy}>Новая версия</button></form>
        <form className="filter-grid" onSubmit={event => submit(event, form => void mutate(`prompts/${item.name}`, json({ version: Number(form.get('version')) }, 'PATCH', headers)))}>
          <label>История<select name="version" defaultValue={item.active}>{item.versions.map(version => <option key={version.version}>{version.version}</option>)}</select></label><button disabled={busy}>Активировать версию</button></form></article>)}</>;
      if (tab === 'documents' || tab === 'templates') {
        const { items, active } = value as UploadList;
        return <><form className="filter-grid" onSubmit={event => submit(event, form => void mutate(tab, { method: 'POST', headers, body: form }))}>
          <label>Файл<input name="file" type="file" required accept={tab === 'documents' ? '.pdf,.docx,.txt' : '.pptx'} /></label>
          {tab === 'documents' && <label>Доступность<select name="classification"><option value="private">Закрытый</option><option value="public">Публичный</option></select></label>}
          <button disabled={busy}>Загрузить и проверить</button></form>
          <ul>{items.map(item => <li key={item.id ?? item.hash}>{item.name} {item.classification && (item.classification === 'private' ? '· Закрытый' : '· Публичный')}
            {item.hash && (item.hash === active?.hash ? ' · Активен' : <button className="secondary" disabled={busy} onClick={() => void mutate(`templates/${item.hash}/activate`, json({}, 'POST', headers))}>Активировать</button>)}</li>)}</ul></>;
      }
      if (tab === 'backups') return <><button disabled={busy} onClick={() => void mutate('backups', json({}, 'POST', headers))}>Создать копию</button>
        {(value as { items: { id: string; created: number; size: number }[] }).items.map(item => <article key={item.id}><h3>{new Date(item.created * 1000).toLocaleString('ru-RU')}</h3>
          <a href={`/api/admin/backups/${item.id}/file`}>Скачать ZIP</a><form className="filter-grid" onSubmit={event => submit(event, form => void mutate(`backups/${item.id}/restore`, json({ confirmation: form.get('confirmation') }, 'POST', headers)))}>
            <label>Для подтверждения введите ВОССТАНОВИТЬ<input name="confirmation" required pattern="ВОССТАНОВИТЬ" /></label><button disabled={busy}>Восстановить данные</button></form></article>)}</>;
      return <ul>{(value as { items: { action: string; created: number }[] }).items.map((row, index) => <li key={index}>{new Date(row.created * 1000).toLocaleString('ru-RU')} · {row.action}</li>)}</ul>;
    }}</Result></section>;
}
