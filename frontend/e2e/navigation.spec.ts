import { test, expect } from '@playwright/test';

test('маршруты, учебные данные и навигация без внешних запросов', async ({ page, baseURL, isMobile }) => {
  const external: string[] = [];
  await page.route('**/*', route => {
    if (new URL(route.request().url()).origin === new URL(baseURL!).origin) return route.continue();
    external.push(route.request().url());
    return route.abort();
  });
  await page.goto('/');
  await expect(page).toHaveTitle('ППР Пульс');
  await expect(page.getByRole('heading', { name: 'ППР Пульс' })).toBeVisible();
  const headline = await page.locator('.dashboard-news-card h3 a').first().innerText();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'К содержанию' })).toBeFocused();
  if (isMobile) await page.getByText('Меню', { exact: true }).click();
  await page.getByRole('navigation').getByRole('link', { name: 'Новости' }).click();
  await expect(page.getByRole('heading', { name: 'Новости', exact: true })).toBeVisible();
  await expect(page.locator('main.app-page .app-page-hero')).toBeVisible();
  await page.getByRole('link', { name: headline }).first().click();
  await expect(page.getByRole('heading', { name: 'Факты и источники' })).toBeVisible();
  await expect(page.locator('main.app-page .app-page-icon')).toBeVisible();
  for (const path of ['/search', '/digests', '/archive', '/sources', '/competitors', '/calendar', '/admin', '/admin/login']) {
    expect((await page.goto(path))?.ok()).toBe(true);
    await expect(page.getByText(/^(DEMO · Учебные данные|LIVE · Сохранённые проверенные публикации)$/)).toBeVisible();
    await expect(page.locator('main.app-page .app-page-hero')).toBeVisible();
    expect(await page.locator('body').evaluate(element => getComputedStyle(element).backgroundColor)).toBe('rgb(245, 250, 254)');
  }
  expect(external).toEqual([]);
});
