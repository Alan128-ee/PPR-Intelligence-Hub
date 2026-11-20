import { test, expect } from '@playwright/test';

test('учебная админ-сессия и закрытая задача резервной копии', async ({ page, request, isMobile }) => {
  test.skip(isMobile || !process.env.PPR_TEST_ADMIN, 'Нужен отдельный тестовый администратор; сценарий выполняется в настольном профиле.');
  await page.goto('/admin');
  await page.getByLabel('Логин').fill('fixture-admin');
  await page.getByLabel('Пароль', { exact: true }).fill('fixture-only-browser-test');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Выйти', exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Выйти', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Копии', exact: true }).click();
  await page.getByRole('button', { name: 'Создать копию' }).click();
  await expect(page.getByText('Готово', { exact: true })).toBeVisible({ timeout: 15000 });
  const job = (await page.getByText(/^Задача /).textContent())?.slice('Задача '.length);
  expect((await request.get(`/api/jobs/${job}`)).status()).toBe(404);
  expect((await request.get(`/api/admin/jobs/${job}`)).status()).toBe(401);
  const href = await page.getByRole('link', { name: 'Скачать ZIP' }).first().getAttribute('href');
  expect((await page.request.get(href!)).ok()).toBe(true);
  await page.getByRole('button', { name: 'Выйти', exact: true }).click();
  await expect(page.getByLabel('Пароль', { exact: true })).toBeVisible();
});
