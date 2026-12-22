import { test, expect, type Page, type APIRequestContext } from '@playwright/test';

const RESULT_URL = process.env.RESULT_URL ?? 'http://localhost:8081';
const POLL_TITLE = process.env.POLL_TITLE ?? 'Cats or Dogs?';
const PASSWORD = 'E2e-Pass-12345-xyz';

const uniqueName = () =>
  `e2e_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`; // <= 32 chars

async function signUp(page: Page, name: string) {
  await page.goto('/signup');
  await page.getByLabel('Username', { exact: true }).fill(name);
  await page.getByLabel('E-mail', { exact: true }).fill(`${name}@example.com`);
  await page.getByLabel('Password', { exact: true }).fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign up' }).click();
}

async function openPoll(page: Page) {
  await page.goto('/');
  await page.getByRole('link', { name: POLL_TITLE }).click();
  await expect(page.getByRole('heading', { name: POLL_TITLE, level: 1 })).toBeVisible();
}

async function dogsVotes(request: APIRequestContext): Promise<number> {
  const res = await request.get(`${RESULT_URL}/api/results`);
  expect(res.ok()).toBeTruthy();
  const body = await res.json();
  const poll = body.polls.find((p: any) => p.title === POLL_TITLE);
  return poll.options.find((o: any) => o.label === 'Dogs').votes;
}

test.describe('services are up', () => {
  test('vote and result health endpoints answer', async ({ request }) => {
    expect((await request.get('/health')).ok()).toBeTruthy();
    expect((await request.get(`${RESULT_URL}/health`)).ok()).toBeTruthy();
  });
});

test.describe('anonymous visitor', () => {
  test('sees the poll but is asked to log in to vote', async ({ page }) => {
    await openPoll(page);
    await expect(page.getByRole('main').getByRole('link', { name: 'Log in' })).toBeVisible();
    await expect(page.locator('#ballot')).toHaveCount(0);
  });
});

test.describe('accounts', () => {
  test('sign up logs the user in, and a duplicate username is refused', async ({ page }) => {
    const name = uniqueName();
    await signUp(page, name);
    await expect(page.locator('.who')).toHaveText(name);

    await page.getByRole('button', { name: 'Log out' }).click();
    await signUp(page, name); // same username again
    await expect(page.getByRole('alert')).toContainText('already registered');
  });

  test('login fails with a wrong password and works with the right one', async ({ page }) => {
    const name = uniqueName();
    await signUp(page, name);
    await page.getByRole('button', { name: 'Log out' }).click();

    await page.goto('/login');
    await page.getByLabel('Username or e-mail').fill(name);
    await page.getByLabel('Password', { exact: true }).fill('Wrong-Password-12345');
    await page.getByRole('button', { name: 'Log in' }).click();
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.locator('.who')).toHaveCount(0);

    await page.getByLabel('Username or e-mail').fill(name);
    await page.getByLabel('Password', { exact: true }).fill(PASSWORD);
    await page.getByRole('button', { name: 'Log in' }).click();
    await expect(page.locator('.who')).toHaveText(name);
  });
});

test.describe('voting', () => {
  test('a user votes once and the vote reaches the live results page', async ({ page, request }) => {
    const before = await dogsVotes(request);

    await signUp(page, uniqueName());
    await openPoll(page);

    const pollId = await page.locator('#ballot').getAttribute('data-poll-id');
    const dogs = page.getByRole('button', { name: 'Dogs' });
    const optionId = await dogs.getAttribute('data-option-id');

    await dogs.click();
    await expect(page.locator('#status')).toHaveText('Thanks, your vote was received!');

    // vote.js reloads the page; the ballot is replaced by the "already voted" notice
    await expect(page.getByText('Thanks, your vote is counted')).toBeVisible();
    await expect(page.locator('#ballot')).toHaveCount(0);

    // vote -> redis -> worker -> postgres
    await expect
      .poll(() => dogsVotes(request), { timeout: 20_000, intervals: [500, 1000] })
      .toBe(before + 1);

    // a second vote through the API is refused
    const csrf = await page.locator('meta[name="csrf-token"]').getAttribute('content');
    const again = await page.request.post(`/polls/${pollId}/vote`, {
      headers: { 'X-CSRF-Token': csrf! },
      data: { option_id: Number(optionId) },
    });
    expect(again.status()).toBe(409);

    // live results page (Socket.IO) shows the new count
    await page.goto(RESULT_URL);
    await expect(page.locator('#connection')).toHaveText('Live');
    const section = page.locator('section.poll')
      .filter({ has: page.getByRole('heading', { name: POLL_TITLE }) });
    await expect(section.locator('.row', { hasText: 'Dogs' })).toContainText(`${before + 1} (`);
  });
});