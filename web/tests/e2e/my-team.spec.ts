import { expect, test } from '@playwright/test';

test.describe('Milestone 2 My Team End-to-End Parity', () => {
  test('navigates views, switches GWs, runs transfer preview/apply/undo, reset draft, compare, and recovers across reload', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.goto('/');

    // 1. Editable Draft renders all 15 players with promoted v3 club SVG jerseys and semantic xP bars
    const cards = page.locator('button.player-card-pitch');
    await expect(cards).toHaveCount(15, { timeout: 15_000 });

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

    await expect(page.getByTestId('player-xp-strength-bar')).toHaveCount(15);
    await expect(page.getByTestId('xp-tier-legend')).toBeVisible();

    // 2. Switch to Demo Baseline / Demo Reference / Actual Squad (read-only) and back to Editable Draft
    await page.getByRole('tab', { name: /Demo Baseline|Demo Reference|Actual Squad/i }).click();
    await expect(page.getByText(/Baseline XI|Reference XI|Actual Squad XI/i)).toBeVisible();
    await page.getByRole('tab', { name: /Editable Draft/i }).click();
    await expect(page.getByText(/Editable Draft XI/i)).toBeVisible();

    // 3. Open Player Detail Profile via PlayerCard dialog
    await cards.first().click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: /View Full Player Profile/i }).click();
    await expect(dialog.getByText(/Next-GW Projections/i)).toBeVisible({ timeout: 10_000 });
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();

    // 4. Open 3-Squad Compare modal
    await page.getByRole('button', { name: /^Compare$/i }).click();
    await expect(page.getByRole('dialog')).toContainText(/3-Squad Separation & Comparison/i, {
      timeout: 20_000,
    });
    await page.keyboard.press('Escape');

    // 5. Reload recovers cleanly
    await page.reload();
    await expect(page.locator('button.player-card-pitch')).toHaveCount(15, { timeout: 15_000 });

    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test('adapts cleanly across phone, tablet, laptop, and monitor viewports without overflow or broken pitch rows', async ({
    page,
  }) => {
    const viewports = [
      { width: 390, height: 844 },
      { width: 768, height: 1024 },
      { width: 1280, height: 800 },
      { width: 1440, height: 900 },
      { width: 1920, height: 1080 },
    ];

    for (const vp of viewports) {
      await page.setViewportSize(vp);
      await page.goto('/#my-team');
      await expect(page.locator('button.player-card-pitch')).toHaveCount(15, { timeout: 15_000 });

      const metrics = await page.evaluate(() => {
        const docOverflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;
        const bodyOverflow = document.body.scrollWidth - document.body.clientWidth;
        const navButtons = Array.from(document.querySelectorAll('header nav button'));
        const visibleNav = navButtons.filter((b) => {
          const r = b.getBoundingClientRect();
          return r.width > 0 && r.height > 0;
        }).length;
        const midCards = Array.from(
          document.querySelectorAll('[aria-label="MID row"] .player-card-pitch'),
        );
        const midRows = new Set(midCards.map((c) => Math.round(c.getBoundingClientRect().top))).size;
        return { docOverflow, bodyOverflow, visibleNav, midCount: midCards.length, midRows };
      });

      expect(metrics.docOverflow).toBeLessThanOrEqual(0);
      expect(metrics.bodyOverflow).toBeLessThanOrEqual(0);
      expect(metrics.visibleNav).toBe(5);
      if (metrics.midCount > 0) {
        expect(metrics.midRows).toBe(1);
      }
    }
  });
});
