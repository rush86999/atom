const { chromium, expect } = require('@playwright/test');
const fs = require('fs');
let checkpoint = 'start';
const navigation = { destination: 'unobserved', loginStatus: null, sessionStatus: null };
const admission = { attempts: 0, firstStatus: null, attached: false, hasRun: false, responseDropped: false };
function recordFailure(error) {
  const failureType = error?.name === 'TimeoutError' ? 'TimeoutError' : 'Error';
  fs.writeFileSync(process.env.PROJECT_BROWSER_WORLD + '/browser-failure.json', JSON.stringify({
    passed: false, source: process.env.PROJECT_SOURCE_SHA, checkpoint, failureType, navigation, admission
  }));
  process.exitCode = 1;
}
process.on('uncaughtExceptionMonitor', recordFailure);
(async () => {
  const front = process.env.PROJECT_FRONTEND;
  const back = process.env.NEXT_PUBLIC_API_URL;
  checkpoint = 'launch_browser';
  const browser = await chromium.launch({headless:true,args:['--disable-background-networking','--disable-default-apps','--no-first-run']});
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(60000);
    await page.route('**/*', route => {
      const origin = new URL(route.request().url()).origin;
      return (origin === front || origin === back) ? route.continue() : route.abort();
    });
    checkpoint = 'verify_source';
    const source = await (await page.request.get(back + '/_source')).json();
    if (source.source !== process.env.PROJECT_SOURCE_SHA) throw Error('Backend source mismatch');
    const editor = '/workflows/editor/htn_invoice_followup';
    checkpoint = 'load_login';
    await page.goto(front + '/login');
    await page.waitForLoadState('networkidle');
    await page.getByTestId('login-email-input').fill('project-browser@example.invalid');
    await page.getByTestId('login-password-input').fill(process.env.PROJECT_BROWSER_PASSWORD);
    page.on('response', response => {
      if (response.request().method() !== 'POST') return;
      const pathname = new URL(response.url()).pathname;
      if (pathname === '/api/auth/login') navigation.loginStatus = response.status();
      if (pathname.startsWith('/api/auth/callback/')) navigation.sessionStatus = response.status();
    });
    page.on('framenavigated', frame => {
      if (frame !== page.mainFrame()) return;
      const pathname = new URL(frame.url()).pathname;
      navigation.destination = pathname === editor ? 'editor'
        : pathname === '/login' ? 'login'
        : pathname === '/dashboard' ? 'dashboard' : 'other';
    });
    navigation.destination = 'login';
    checkpoint = 'submit_login';
    await page.getByTestId('login-submit-button').press("Enter");
    checkpoint = 'verify_login_session';
    await expect.poll(async () => {
      const response = await page.request.get(front + '/api/auth/session');
      if (!response.ok()) return false;
      const session = await response.json();
      return typeof session?.user?.id === 'string' && session.user.id.length > 0;
    }, {timeout:90000}).toBe(true);
    checkpoint = 'open_authenticated_editor';
    const editorResponse = await page.goto(front + editor);
    navigation.editorStatus = editorResponse?.status() ?? null;
    await expect(page).toHaveURL(new RegExp(editor+'(?:$|\\?)'), {timeout:90000});
    const attempts = [];
    let first;
    await page.route('**/api/workflow-templates/htn_invoice_followup/execute', async route => {
      attempts.push(route.request().headers()['idempotency-key']);
      admission.attempts = attempts.length;
      if (attempts.length !== 1) return route.continue();
      const response = await route.fetch();
      admission.firstStatus = response.status();
      first = await response.json();
      admission.attached = first.workflow_status === 'attached';
      admission.hasRun = typeof first.run_id === 'string' && first.run_id.length > 0;
      if (response.status() !== 200 || !admission.attached || !admission.hasRun) {
        await route.fulfill({response});
        return;
      }
      await route.abort('failed');
      admission.responseDropped = true;
    });
    async function submit() {
      await page.getByRole('button', {name:'Run',exact:true}).press("Enter");
      await page.getByLabel(/Invoice number/i).fill('INV-920');
      await page.getByRole('button', {name:'Run workflow',exact:true}).press("Enter");
    }
    checkpoint = 'submit_invoice';
    await submit();
    checkpoint = 'verify_first_commit';
    await expect.poll(() => admission.firstStatus, {timeout:30000}).not.toBeNull();
    if (admission.firstStatus !== 200 || !admission.attached || !admission.hasRun) {
      throw Error('First invoice request did not produce an attached assignment');
    }
    await expect.poll(() => admission.responseDropped).toBe(true);
    checkpoint = 'verify_lost_response_notice';
    await expect(page.locator('#__next').getByText('Failed to fetch', {exact:true})).toBeVisible();
    checkpoint = 'reload_editor';
    await page.reload();
    checkpoint = 'submit_replay';
    const [confirmation] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/htn_invoice_followup/execute') &&
        response.request().method() === 'POST'),
      submit(),
    ]);
    checkpoint = 'read_replay_response';
    const original = await confirmation.json();
    if (!attempts[0] || attempts.length !== 2 || attempts[0] !== attempts[1] ||
        original.execution_id !== first.execution_id || original.run_id !== first.run_id) {
      throw Error('Retry did not recover original execution and assignment');
    }
    checkpoint = 'verify_assignment_link';
    await expect(page.getByRole('link',{name:'Open invoice assignment'}))
      .toHaveAttribute('href','/goal-runs/'+first.run_id);
    fs.writeFileSync(process.env.PROJECT_BROWSER_WORLD + '/browser-identities.private.json',
      JSON.stringify({execution: first.execution_id, assignment: first.run_id}), {mode: 0o600});
    fs.writeFileSync(process.env.PROJECT_BROWSER_WORLD + '/browser-result.json', JSON.stringify({
      passed:true, source:source.source, browser:'Playwright Chromium', canonicalLogin:true, firstCommitResponseDropped:true,
      attempts:attempts.length, identicalRequestKey:true, sameExecution:true, sameAssignment:true, linkedAssignment:true
    }, null, 2));
  } finally {
    await browser.close();
  }
})().catch(recordFailure);
