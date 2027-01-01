import { expect, test } from '@playwright/test';

test.describe('Milestone 1 React Foundation Smoke', () => {
  test('renders live squad PlayerCards with v3 club SVG jerseys and opens Radix Dialog cleanly', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        consoleErrors.push(msg.text());
      }
    });
    page.on('pageerror', (err) => {
      pageErrors.push(err.message);
    });

    await page.goto('/');

    await expect(page.getByText('Decision Engine')).toBeVisible();
    await expect(page.getByText('// 26/27')).toBeVisible();

    // Wait for live PlayerCards fetched via TanStack Query
    const cards = page.locator('button.player-card-pitch');
    await expect(cards.first()).toBeVisible({ timeout: 15_000 });
    expect(await cards.count()).toBeGreaterThanOrEqual(15);

    // Ensure every rendered v3 club kit SVG finishes loading cleanly
    await expect
      .poll(
        async () =>
          page.evaluate(() => {
            const imgs = Array.from(
              document.querySelectorAll('img.pitch-kit-img'),
            ) as HTMLImageElement[];
            return imgs
              .filter((img) => !img.complete || img.naturalWidth === 0)
              .map((img) => img.getAttribute('src'));
          }),
        { timeout: 10_000 },
      )
      .toEqual([]);

    // Open Radix Dialog by clicking the first PlayerCard
    await cards.first().click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();

    // Close dialog via Escape
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();

    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
  });
});
