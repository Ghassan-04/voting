const { test, expect } = require('@playwright/test');

test('vote page loads', async ({ page }) => {
  const response = await page.goto('http://localhost:8080');
  expect(response.ok()).toBeTruthy();
});
