'use client';

import { useCallback, useEffect, useState } from 'react';
import { Activity, ChevronDown, ChevronUp, X } from 'lucide-react';
import { api, type Job } from '../services/api';
import { JobPanel, isTerminalJob } from './jobs';
import { jobAddedEvent, saveJobIds, storedJobIds } from './jobPersistence';

export function ActiveJobsPanel() {
  const [ids, setIds] = useState<string[]>([]);
  const [jobs, setJobs] = useState<Record<string, Job>>({});
  const [collapsed, setCollapsed] = useState(false);
  const [error, setError] = useState('');

  const restore = useCallback(async () => {
    try {
      const result = await api<{ items: Job[] }>('jobs');
      const active = result.items.filter(job => !isTerminalJob(job.status)).map(job => job.id);
      const merged = [...new Set([...active, ...storedJobIds()])].slice(0, 20);
      saveJobIds(merged);
      setIds(merged);
      setError('');
    } catch (failure) {
      setIds(storedJobIds());
      setError(failure instanceof Error ? failure.message : 'Не удалось восстановить список задач.');
    }
  }, []);

  useEffect(() => {
    void restore();
    const added = (event: Event) => {
      const id = (event as CustomEvent<string>).detail;
      if (id) setIds(items => [id, ...items.filter(item => item !== id)].slice(0, 20));
    };
    window.addEventListener(jobAddedEvent, added);
    const timer = window.setInterval(() => void restore(), 5000);
    return () => { window.removeEventListener(jobAddedEvent, added); window.clearInterval(timer); };
  }, [restore]);

  function dismiss(id: string) {
    const next = ids.filter(item => item !== id);
    saveJobIds(next);
    setIds(next);
    setJobs(value => { const copy = { ...value }; delete copy[id]; return copy; });
  }

  if (!ids.length && !error) return null;
  return <aside className="active-jobs" aria-label="Активные проверки">
    <header className="active-jobs-header"><span className="active-jobs-title"><Activity aria-hidden size={18} /> Проверки <strong>{ids.length}</strong></span>
      <button type="button" onClick={() => setCollapsed(value => !value)} aria-expanded={!collapsed} aria-label={collapsed ? 'Развернуть панель проверок' : 'Свернуть панель проверок'}>{collapsed ? <ChevronUp aria-hidden size={18} /> : <ChevronDown aria-hidden size={18} />}</button></header>
    {!collapsed && <div className="active-jobs-body">{error && <p className="active-jobs-error" role="alert">{error}</p>}
      {ids.map(id => <div className="active-job" key={id}><JobPanel id={id} compact onState={job => setJobs(value => ({ ...value, [id]: job }))} />
        {jobs[id] && isTerminalJob(jobs[id].status) && <button className="active-job-dismiss" type="button" onClick={() => dismiss(id)}><X aria-hidden size={14} /> Скрыть результат</button>}</div>)}</div>}
  </aside>;
}
