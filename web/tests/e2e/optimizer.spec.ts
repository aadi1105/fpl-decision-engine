import { expect, test } from '@playwright/test';

test.describe('Milestone 3 Theoretical Optimal & My Team Integration', () => {
  test('switches between My Team and Theoretical Optimal, solves modes/budget, filters diagnostics, and recovers across refresh', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.goto('/#optimizer');

    // Auto-solves Theoretical Optimal on entry
    await expect(page.getByText('Theoretical Optimal XI')).toBeVisible({ timeout: 15_000 });
    await expect(page.locator('button.player-card-pitch')).toHaveCount(15, { timeout: 30_000 });

    // Diagnostics table loads and filters by position
    const diagTable = page.locator('aside table');
    await expect(diagTable.locator('tbody tr').first()).toBeVisible({ timeout: 20_000 });
    await page.getByRole('button', { name: 'MID', exact: true }).click();
    await expect(diagTable.locator('tbody tr').first()).toContainText('MID');

    // Switch to 1-GW horizon and verify re-solve
    await page.locator('#mode-select').selectOption('CURRENT_GW_ONLY');
    await expect(page.getByText('1-GW HORIZON', { exact: true })).toBeVisible();

    // Direct refresh on /#optimizer preserves Theoretical Optimal view
    await page.reload();
    await expect(page.getByText('Theoretical Optimal XI')).toBeVisible({ timeout: 15_000 });

    // Jump seamlessly back to My Team Editable Draft
    await page.getByRole('tab', { name: /Editable Draft/i }).click();
    await expect(page.getByText(/Editable Draft XI/i)).toBeVisible({ timeout: 15_000 });

    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
  });
});
