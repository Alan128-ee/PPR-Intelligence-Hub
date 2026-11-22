'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { api, type Job } from '../services/api';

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

export function JobPanel({ id, onDone, admin = false, csrf }: { id: string; onDone?: () => void; admin?: boolean; csrf?: string }) {
  const [job, setJob] = useState<Job>();
  const [error, setError] = useState('');
  const [attempt, retry] = useState(0);
  const callback = useRef(onDone);
  const endpoint = `${admin ? 'admin/' : ''}jobs/${id}`;
  useEffect(() => { callback.current = onDone; }, [onDone]);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const value = await api<Job>(endpoint, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setJob(value);
        if (terminal.has(value.status)) callback.current?.();
        else timer = setTimeout(poll, 800);
      } catch (failure) { if (!controller.signal.aborted && failure instanceof Error) setError(failure.message); }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [endpoint, attempt]);
  const cancel = useAction(() => api<Job>(`${endpoint}/cancel`, { method: 'POST', headers: csrf ? { 'X-CSRF-Token': csrf } : {} }));
  return <article aria-live="polite"><p className="meta">Задача {id}</p>
    {error && <p role="alert">{error} <button onClick={() => { setError(''); retry(count => count + 1); }}>Повторить проверку</button></p>}
    {job ? <><strong>{labels[job.stage] ?? labels[job.status] ?? job.status}</strong>
      {job.progress !== null && <progress max={100} value={job.progress} aria-label="Прогресс задачи" />}
      {Object.keys(job.counts).length > 0 && <p>Найдено: {job.counts.found ?? 0}; проверено: {job.counts.checked ?? 0}; отклонено: {job.counts.rejected ?? 0}; дублей: {job.counts.duplicates ?? 0}; сохранено: {job.counts.saved ?? 0}; поисковых запросов: {job.counts.searches ?? 0}</p>}
      {job.paid && job.result?.budget_usd !== undefined && <p>Расход запуска: ${job.result.spent_usd?.toFixed(6) ?? '0.000000'} из $0.50</p>}
      {job.result?.stop_message && <p>{job.result.stop_message}</p>}
      {job.errors.map((message, index) => <p key={index}>{message}</p>)}
      {!terminal.has(job.status) && <button disabled={cancel.busy || Boolean(cancel.result)} onClick={cancel.run}>Отменить</button>}
      {cancel.error && <p role="alert">{cancel.error}</p>}
      {job.result?.digest_id && <Link href={`/archive/${job.result.digest_id}`}>Открыть выпуск</Link>}
    </> : <p>Получаем состояние…</p>}</article>;
}
