export type EventAnalysis = { conclusion?: string; factual_basis?: string[]; causes?: string; impact_ppr?: string; impact_clients?: string; risks?: string; opportunities?: string; consequences?: string; recommendations?: string; assumptions?: string; limitations?: string; scores?: number[] };
export type EventRecord = { id: string; mode: 'DEMO' | 'LIVE'; topic: string; publication_date: string; title: string; summary: string; score: number; version: number; status: string; important: boolean; products: string[]; evidence: { id: string; name: string; url: string; date: string; claim: string }[]; analysis: EventAnalysis; calendar?: { date: string; date_type: string; law_status: string }; comparison?: { confirmed: string; operator: string; tariff: string | null; coverage: string | null } };
export type News = { items: EventRecord[]; total: number; coverage: string; counts: Record<string, number> };
export type Status = { mode: 'DEMO' | 'LIVE'; paid_enabled: boolean; run_budget_usd?: number; max_publications_per_run?: number; topics: Record<string, string>; today: string; last_refresh: { at: string; status: string } | null };
export type Job = { recovery?: { can_resume: boolean; can_restart: boolean; reason: string }; paid?: boolean; id: string; status: string; stage: string; date_from?: string; date_to?: string; run_budget_usd?: number; counts: Record<string, number>; progress: number | null; result?: { digest_id?: string; rejection_reasons?: { reason: string; count: number }[]; unverified_candidates?: { url: string; title: string; reason: string }[]; source_failures?: { source_id: string; reason: string }[]; warnings?: string[]; stop_reason?: string; stop_message?: string; budget_usd?: number; spent_usd?: number }; errors: string[] };
export type Source = { id: string; name: string; section_url: string; topic: string; kind: string; status: string; enabled: boolean; last_success: string | null; access_policy: string; trust: number };
export type Digest = { id: string; version: number; date_from: string; date_to: string; topics: string[]; formats: string[]; events?: EventRecord[]; overall_analysis?: { trends: string; relationships: string; strategic_conclusions: string; recommendations: string }; status: string };

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/${path}`, { cache: 'no-store', ...init });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.detail?.message ?? 'Не удалось получить данные. Повторите попытку.');
  }
  return response.json();
}

export function json(body: unknown, method = 'POST', headers?: Record<string, string>): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body) };
}
