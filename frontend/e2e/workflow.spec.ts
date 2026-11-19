import { test, expect } from '@playwright/test';

test('сбор, поиск, архив и оба формата выпуска', async ({ page, request, isMobile, baseURL }, info) => {
  test.skip(isMobile, 'Сквозная запись выполняется один раз; маршруты проверяются в обоих профилях.');
  const unexpected: string[] = [];
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin === new URL(baseURL!).origin) return route.continue();
    unexpected.push(url.href);
    return route.abort();
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Обновить учебные новости' }).click();
  await expect(page.getByText('Готово частично', { exact: true })).toBeVisible({ timeout: 10000 });
  await page.goto('/search');
  await page.getByRole('searchbox', { name: 'Запрос' }).fill('стоимость топлива');
  await page.getByRole('button', { name: 'Подготовить поиск' }).click();
  await page.getByRole('button', { name: 'Искать', exact: true }).click();
  await expect(page.getByRole('link', { name: 'Учебный обзор стоимости топлива' })).toBeVisible({ timeout: 10000 });
  await page.getByRole('checkbox', { name: 'Разрешить дополнительный поиск по учебным данным' }).check();
  await page.getByRole('button', { name: 'Подготовить поиск' }).click();
  await page.getByRole('button', { name: 'Искать', exact: true }).click();
  await expect(page.getByText('Готово частично', { exact: true })).toBeVisible({ timeout: 10000 });
  await page.goto('/digests');
  await page.getByLabel('Дата с', { exact: true }).fill('2026-11-10');
  await page.getByLabel('Дата по', { exact: true }).fill('2026-11-16');
  await page.getByRole('button', { name: 'Проверить параметры' }).click();
  await page.getByRole('button', { name: 'Сформировать дайджест' }).click();
  await page.getByRole('link', { name: 'Открыть выпуск' }).click({ timeout: 15000 });
  await expect(page.getByRole('heading', { name: 'Выпуск дайджеста' })).toBeVisible();
  for (const format of ['HTML', 'PPTX']) {
    const href = await page.getByRole('link', { name: `Скачать ${format}` }).getAttribute('href');
    const result = await request.get(href!);
    expect(result.ok()).toBe(true);
    expect(result.headers()['content-disposition']).toMatch(/attachment/);
    const data = await result.body();
    if (format === 'HTML') {
      expect(data.toString()).toContain('DEMO');
      const offline = await page.context().newPage();
      await offline.route('**/*', route => { unexpected.push(route.request().url()); return route.abort(); });
      await offline.setContent(data.toString());
      await expect(offline.locator('body')).toContainText('DEMO');
      await offline.close();
    } else expect(data.subarray(0, 4).toString('hex')).toBe('504b0304');
    await info.attach(`demo.${format.toLowerCase()}`, { body: data, contentType: result.headers()['content-type'] });
  }
  await page.goto('/archive');
  await expect(page.getByRole('link', { name: '2026-11-10 — 2026-11-16' }).first()).toBeVisible();
  expect(unexpected).toEqual([]);
});
