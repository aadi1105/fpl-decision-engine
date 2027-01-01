import { expect, test } from '@playwright/test';

test.describe('Milestone 4 Player Explorer, Model Audit & 4-Screen Integration', () => {
  test('navigates across all four areas, filters explorer, inspects player detail, verifies model audit charts & survives refresh', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));

    // 1. Start on My Team
    await page.goto('/#my-team');
    await expect(page.getByRole('button', { name: 'My Team' })).toHaveAttribute('aria-current', 'page');

    // 2. Navigate to Player Explorer
    await page.getByRole('button', { name: 'Player Explorer' }).click();
    await expect(page.getByText('PLAYER EXPLORER & RESEARCH TOOL')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('explorer-count-badge')).toContainText(/Showing \d+ of \d+ Players/, {
      timeout: 20_000,
    });

    // Search & filter in Explorer
    await page.getByLabel('Search player name or club').fill('ARS');
    await expect(page.getByTestId('explorer-count-badge')).toContainText(/Showing \d+ of \d+ Players/);

    // Direct refresh preserves #explorer
    await page.reload();
    await expect(page.getByText('PLAYER EXPLORER & RESEARCH TOOL')).toBeVisible({ timeout: 15_000 });

    // Open Player Detail dialog from Explorer
    const firstCardButton = page.locator('section[aria-label="Player Database"] article button').first();
    await firstCardButton.click();
    await expect(page.getByRole('dialog')).toBeVisible({ timeout: 15_000 });
    await page.getByLabel('Close dialog').click();

    // 3. Navigate to Model Audit
    await page.getByRole('button', { name: 'Model Audit' }).click();
    await expect(page.getByText('EXPECTED MINUTES & ROLE COMPETITION AUDIT')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('audit-count-badge')).toContainText(/Showing \d+ of \d+/, {
      timeout: 25_000,
    });
    await expect(
      page.getByRole('img', { name: /Scatter plot comparing Model Expected Points/i }),
    ).toBeVisible();

    // Direct refresh preserves #model-audit
    await page.reload();
    await expect(page.getByText('EXPECTED MINUTES & ROLE COMPETITION AUDIT')).toBeVisible({ timeout: 15_000 });

    // 4. Return to My Team cleanly
    await page.getByRole('button', { name: 'My Team' }).click();
    await expect(page.getByRole('button', { name: 'My Team' })).toHaveAttribute('aria-current', 'page');

    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test('Model Audit scatter plot hover & focus show floating tooltip with zero layout shift, no edge clipping, and working click-to-profile', async ({
    page,
  }) => {
    await page.goto('/#model-audit');
    await expect(page.getByText('EXPECTED MINUTES & ROLE COMPETITION AUDIT')).toBeVisible({ timeout: 20_000 });
    const svg = page.getByTestId('scatter-plot-svg');
    const card = page.getByTestId('scatter-chart-card');
    await expect(svg).toBeVisible({ timeout: 20_000 });

    const readRects = async () => {
      const [cardRect, svgRect] = await Promise.all([card.boundingBox(), svg.boundingBox()]);
      expect(cardRect).not.toBeNull();
      expect(svgRect).not.toBeNull();
      return { cardRect: cardRect!, svgRect: svgRect! };
    };

    await card.scrollIntoViewIfNeeded();
    const baseline = await readRects();

    // Locate unoccluded extreme edge points (leftmost, rightmost, topmost) to verify layout stability and non-clipping
    const edgeIndices = await page.evaluate(() => {
      const circles = Array.from(document.querySelectorAll('[data-testid="scatter-plot-svg"] circle'));
      let leftIdx = -1;
      let rightIdx = -1;
      let topIdx = -1;
      let minCx = Infinity;
      let maxCx = -Infinity;
      let minCy = Infinity;
      circles.forEach((c, i) => {
        const rect = c.getBoundingClientRect();
        const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
        if (hit !== c) return;
        const cx = parseFloat(c.getAttribute('cx') || '0');
        const cy = parseFloat(c.getAttribute('cy') || '0');
        if (cx <= minCx) {
          minCx = cx;
          leftIdx = i;
        }
        if (cx >= maxCx) {
          maxCx = cx;
          rightIdx = i;
        }
        if (cy <= minCy) {
          minCy = cy;
          topIdx = i;
        }
      });
      return { leftIdx, rightIdx, topIdx };
    });
    expect(edgeIndices.leftIdx).toBeGreaterThanOrEqual(0);
    expect(edgeIndices.rightIdx).toBeGreaterThanOrEqual(0);
    expect(edgeIndices.topIdx).toBeGreaterThanOrEqual(0);

    const viewport = page.viewportSize()!;
    const tooltip = page.getByTestId('scatter-hover-tooltip');

    // 1–3 & 5: Hover rightmost, leftmost, and topmost points — verify 0px shift & no viewport clipping
    for (const idx of [edgeIndices.rightIdx, edgeIndices.leftIdx, edgeIndices.topIdx]) {
      const circle = svg.locator('circle').nth(idx);
      const label = (await circle.getAttribute('aria-label')) ?? '';
      const expectedName = label.split(' (')[0] ?? '';

      await circle.hover();
      await expect(tooltip).toBeVisible();
      await expect(tooltip).toContainText(expectedName);

      const during = await readRects();
      expect(during.cardRect).toEqual(baseline.cardRect);
      expect(during.svgRect).toEqual(baseline.svgRect);

      const tipBox = await tooltip.boundingBox();
      expect(tipBox).not.toBeNull();
      expect(tipBox!.x).toBeGreaterThanOrEqual(0);
      expect(tipBox!.y).toBeGreaterThanOrEqual(0);
      expect(tipBox!.x + tipBox!.width).toBeLessThanOrEqual(viewport.width);
      expect(tipBox!.y + tipBox!.height).toBeLessThanOrEqual(viewport.height);
    }

    // 4: Leave the chart -> tooltip disappears with 0px shift
    await page.mouse.move(5, 5);
    await expect(tooltip).toBeHidden();
    const afterLeave = await readRects();
    expect(afterLeave.cardRect).toEqual(baseline.cardRect);
    expect(afterLeave.svgRect).toEqual(baseline.svgRect);

    // 6: Keyboard focus reveals tooltip with 0px shift
    const rightCircle = svg.locator('circle').nth(edgeIndices.rightIdx);
    const rightLabel = (await rightCircle.getAttribute('aria-label')) ?? '';
    const rightName = rightLabel.split(' (')[0] ?? '';
    await rightCircle.focus();
    await expect(tooltip).toBeVisible();
    await expect(tooltip).toContainText(rightName);
    const duringFocus = await readRects();
    expect(duringFocus.cardRect).toEqual(baseline.cardRect);
    expect(duringFocus.svgRect).toEqual(baseline.svgRect);

    // 7: Clicking a point opens the shared PlayerDetailDialog for that player
    await rightCircle.click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog).toContainText(rightName);
    await page.getByLabel('Close dialog').click();
  });
});
