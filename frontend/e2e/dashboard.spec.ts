import { test, expect } from '@playwright/test';

const event = {
  id: 'event-1', mode: 'DEMO', topic: 'fuel', publication_date: '2026-11-13',
  title: 'Учебное изменение расходов на дизель', summary: 'Как изменение стоимости дизеля может повлиять на планирование расходов корпоративного автопарка.',
  score: 82, version: 1, status: 'published', important: true, products: [], analysis: {},
  evidence: [{ id: 'e1', name: 'Учебный источник', url: 'https://example.test/news', date: '2026-11-13', claim: 'Учебный факт' }],
};

test('главная: обновления работают в DEMO, LIVE требует подтверждения', async ({ page }, testInfo) => {
  const refreshes: Record<string, unknown>[] = [];
  const jobs: Record<string, unknown>[] = [];
  await page.route('**/api/status', route => route.fulfill({ json: { mode: 'DEMO', paid_enabled: true, run_budget_usd: 0.5, max_publications_per_run: 30, topics: {}, today: '2026-11-26', last_refresh: null } }));
  await page.route(/\/api\/news\?.*$/, route => route.fulfill({ json: { items: [event], total: 1, coverage: 'fixture', counts: { company: 1, fuel: 2, competitors: 1, law: 1 } } }));
  await page.route('**/api/news/refresh', async route => {
    refreshes.push(route.request().postDataJSON());
    const id = `job-${refreshes.length}`;
    jobs.unshift({ id, paid: false, status: 'ready', stage: 'ready', counts: { found: refreshes.length + 1, saved: 1 }, progress: 100, result: {}, errors: [] });
    await route.fulfill({ status: 202, json: { job_id: id } });
  });
  await page.route('**/api/jobs', route => route.fulfill({ json: { items: jobs } }));
  await page.route('**/api/jobs/*', route => { const id = route.request().url().split('/').at(-1); return route.fulfill({ json: jobs.find(item => item.id === id) }); });

  await page.goto('/');
  await expect(page).toHaveTitle('ППР Пульс');
  await expect(page.getByRole('heading', { name: 'ППР Пульс' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Учебное изменение расходов на дизель' }).first()).toBeVisible();

  await page.getByRole('button', { name: 'Полное обновление' }).click();
  await expect.poll(() => refreshes.length).toBe(1);
  expect(refreshes[0]).toMatchObject({ mode: 'DEMO', confirm_paid: false, initial_load: true });
  await expect(page.getByLabel('Активные проверки').getByText('Задача job-1')).toBeVisible();

  await page.getByRole('button', { name: 'Обновление за период' }).click();
  await page.getByLabel('Дата начала обновления').fill('2026-11-01');
  await page.getByLabel('Дата окончания обновления').fill('2026-11-10');
  await page.getByRole('button', { name: 'Запустить обновление' }).click();
  await expect.poll(() => refreshes.length).toBe(2);
  expect(refreshes[1]).toMatchObject({ mode: 'DEMO', confirm_paid: false, date_from: '2026-11-01', date_to: '2026-11-10' });
  await expect(page.getByLabel('Активные проверки').getByText('Задача job-2')).toBeVisible();

  await page.reload();
  await expect(page.getByLabel('Активные проверки').getByText('Задача job-1')).toBeVisible();
  await expect(page.getByLabel('Активные проверки').getByText('Задача job-2')).toBeVisible();
  await page.goto('/news');
  await expect(page.getByLabel('Активные проверки').getByText('Результат:').first()).toBeVisible();
  expect(refreshes).toHaveLength(2);
  await page.goto('/');

  await page.getByLabel('Режим сбора').selectOption('LIVE');
  await expect(page.getByRole('button', { name: 'Полное обновление' })).toBeDisabled();
  await page.getByRole('checkbox', { name: /Подтверждаю платный сбор/ }).check();
  await expect(page.getByRole('button', { name: 'Полное обновление' })).toBeEnabled();
  expect(refreshes).toHaveLength(2);

  const screenshot = testInfo.outputPath('dashboard.png');
  await page.screenshot({ path: screenshot, fullPage: true });
  await testInfo.attach('dashboard.png', { path: screenshot, contentType: 'image/png' });
});
