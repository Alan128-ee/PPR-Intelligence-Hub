'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { api, json, type Job } from '../services/api';
import { jobFinishedEvent, rememberJob } from './jobPersistence';

export function useAction<T>(action: () => Promise<T>) {
  const [state, setState] = useState<{ busy: boolean; result?: T; error?: string }>({ busy: false });
  async function run() {
    setState({ busy: true });
    try { setState({ busy: false, result: await action() }); }
    catch (failure) { setState({ busy: false, error: failure instanceof Error ? failure.message : 'Операция завершилась ошибкой.' }); }
  }
  return { ...state, run };
}

const labels: Record<string, string> = { queued: 'В очереди', collecting: 'Сбор', verifying: 'Проверка', analyzing: 'Анализ', persisting: 'Сохранение', rendering: 'Экспорт', ready: 'Готово', partial: 'Готово частично', failed: 'Ошибка', cancelled: 'Отменено' };
const terminal = new Set(['ready', 'partial', 'failed', 'cancelled']);
export const isTerminalJob = (status: string) => terminal.has(status);

export function JobPanel({ id, onDone, onState, admin = false, csrf, compact = false }: { id: string; onDone?: () => void; onState?: (job: Job) => void; admin?: boolean; csrf?: string; compact?: boolean }) {
  const [job, setJob] = useState<Job>();
  const [error, setError] = useState('');
  const [attempt, retry] = useState(0);
  const [replacementId, setReplacementId] = useState<string>();
  const [confirmResume, setConfirmResume] = useState(false);
  const callback = useRef(onDone);
  const stateCallback = useRef(onState);
  const endpoint = `${admin ? 'admin/' : ''}jobs/${replacementId ?? id}`;
  useEffect(() => { callback.current = onDone; }, [onDone]);
  useEffect(() => { stateCallback.current = onState; }, [onState]);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const value = await api<Job>(endpoint, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setJob(value);
        stateCallback.current?.(value);
        if (terminal.has(value.status)) { callback.current?.(); window.dispatchEvent(new CustomEvent(jobFinishedEvent, { detail: value.id })); }
        else timer = setTimeout(poll, 800);
      } catch (failure) { if (!controller.signal.aborted && failure instanceof Error) setError(failure.message); }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [endpoint, attempt]);
  const cancel = useAction(() => api<Job>(`${endpoint}/cancel`, { method: 'POST', headers: csrf ? { 'X-CSRF-Token': csrf } : {} }));
  const resume = useAction(async () => { const result = await api<{ job_id: string }>(`${endpoint}/${job?.recovery?.can_restart ? 'restart' : 'resume'}`, json({ confirm_paid: confirmResume })); rememberJob(result.job_id); setReplacementId(result.job_id); setConfirmResume(false); retry(value => value + 1); return result; });
  return <article className={compact ? 'job-panel job-panel-compact' : 'job-panel'} aria-live="polite"><p className="meta">Задача {replacementId ?? id}</p>
    {error && <p role="alert">{error} <button onClick={() => { setError(''); retry(count => count + 1); }}>Повторить проверку</button></p>}
    {job ? <><strong>{labels[job.stage] ?? labels[job.status] ?? job.status}</strong>
      {job.paid && <p>Период: {job.date_from ?? '—'} — {job.date_to ?? '—'}; лимит запуска: ${(job.run_budget_usd ?? 0.50).toFixed(2)}</p>}
      {job.progress !== null && <progress max={100} value={job.progress} aria-label="Прогресс задачи" />}
      {Object.keys(job.counts).length > 0 && <p>Проверено источников: {job.counts.sources_checked ?? 0}; недоступно источников: {job.counts.sources_failed ?? 0}; найдено: {job.counts.found ?? 0}; проверено: {job.counts.checked ?? 0}; отклонено: {job.counts.rejected ?? 0}; ожидает подтверждения: {job.counts.unverified ?? 0}; дублей: {job.counts.duplicates ?? 0}; неопределённых вызовов: {job.counts.uncertain ?? 0}; сохранено: {job.counts.saved ?? 0}; поисковых запросов: {job.counts.searches ?? 0}</p>}
      {terminal.has(job.status) && <p className="job-result"><strong>Результат:</strong> найдено {job.counts.found ?? 0}, сохранено {job.counts.saved ?? 0}. {job.errors.length ? job.errors.join(' ') : labels[job.status] ?? job.status}</p>}
      {job.paid && job.result?.budget_usd !== undefined && <p>Расход запуска: ${job.result.spent_usd?.toFixed(6) ?? '0.000000'} из $0.50</p>}
      {job.result?.stop_message && <p>{job.result.stop_message}</p>}
      {job.paid && (job.recovery?.can_resume || job.recovery?.can_restart) && <><label><input type="checkbox" checked={confirmResume} onChange={event => setConfirmResume(event.target.checked)}/>{job.recovery?.can_restart ? 'Подтверждаю новый ручной запуск с отдельным бюджетом до $0.50. Прежний резерв сохраняется.' : 'Подтверждаю продолжение в остатке исходного бюджета $0.50.'}</label><button disabled={!confirmResume || resume.busy} onClick={resume.run}>{job.recovery?.can_restart ? 'Начать новый ручной запуск' : 'Продолжить сбор'}</button>{job.recovery?.reason && <p>{job.recovery.reason}</p>}{resume.error && <p role="alert">{resume.error}</p>}</>}
      {job.result?.rejection_reasons?.map(item => <p key={item.reason}>{item.reason}: {item.count}</p>)}
      {job.result?.unverified_candidates?.map(item => <p key={item.url}>Не опубликовано: {item.title || item.url}. {item.reason}</p>)}
      {job.result?.source_failures?.map(item => <p key={item.source_id}>Источник {item.source_id}: {item.reason}</p>)}
      {job.result?.warnings?.map((warning,index) => <p key={`warning-${index}`}>{warning}</p>)}
      {job.errors.map((message, index) => <p key={index}>{message}</p>)}
      {!terminal.has(job.status) && <button disabled={cancel.busy || Boolean(cancel.result)} onClick={cancel.run}>Отменить</button>}
      {cancel.error && <p role="alert">{cancel.error}</p>}
      {job.result?.digest_id && <Link href={`/archive/${job.result.digest_id}`}>Открыть выпуск</Link>}
    </> : <p>Получаем состояние…</p>}</article>;
}
