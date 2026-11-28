const storageKey = 'ppr-visible-job-ids';
export const jobAddedEvent = 'ppr-job-added';
export const jobFinishedEvent = 'ppr-job-finished';

export function storedJobIds() {
  if (typeof window === 'undefined') return [];
  try {
    const value = JSON.parse(localStorage.getItem(storageKey) ?? '[]');
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string').slice(0, 20) : [];
  } catch { return []; }
}

export function saveJobIds(ids: string[]) {
  localStorage.setItem(storageKey, JSON.stringify([...new Set(ids)].slice(0, 20)));
}

export function rememberJob(id: string) {
  if (typeof window === 'undefined' || !id) return;
  saveJobIds([id, ...storedJobIds().filter(item => item !== id)]);
  window.dispatchEvent(new CustomEvent(jobAddedEvent, { detail: id }));
}
