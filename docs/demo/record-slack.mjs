// Drives the real Slack web client (the user's own signed-in profile) and records it. Every reply comes from the deployed bot.
import { chromium } from 'playwright-core';
const MODE = process.argv[2] ?? 'record'; // 'prep' tidies the account without recording; 'record' makes the video
const DM = 'https://app.slack.com/client/T0CN4FE42G1/D0CMXG13P4M';
const context = await chromium.launchPersistentContext('slack-profile', {
  channel: 'chrome', headless: true, viewport: { width: 1280, height: 800 },
  ...(MODE === 'record' ? { recordVideo: { dir: 'out-slack', size: { width: 1280, height: 800 } } } : {}),
  ignoreDefaultArgs: ['--enable-automation'], args: ['--disable-blink-features=AutomationControlled'],
});
// The DM's earlier messages cannot be deleted from Slack, so the recording hides everything sent before it began.
// Nothing is faked: only messages older than the recording are kept out of the picture.
if (MODE === 'record') await context.addInitScript((cutoff) => {
  const hide = () => document.querySelectorAll('[data-qa="virtual-list-item"][data-item-key]').forEach((item) => {
    const key = item.getAttribute('data-item-key');
    const old = /^\d{10}\.\d+$/.test(key) ? parseFloat(key) < cutoff : /^\d{13}\./.test(key); // a message before the cutoff, or a day divider
    if (old) item.style.visibility = 'hidden';
  });
  new MutationObserver(hide).observe(document, { childList: true, subtree: true }); // `document`: at this point the page has no <html> yet
  setInterval(hide, 250);
}, Date.now() / 1000);
const page = context.pages()[0] ?? await context.newPage();
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
const pause = (ms) => page.waitForTimeout(ms);
const messages = page.locator('[data-qa="message_container"]');
const lastText = async () => (await messages.last().innerText().catch(() => '')).replace(/\s+/g, ' ');

async function overlay() {
  await page.evaluate(() => {
    const cap = document.createElement('div'); cap.id = 'demo-caption';
    Object.assign(cap.style, { position: 'fixed', left: '50%', top: '5px', transform: 'translateX(-50%)', zIndex: 99999, background: 'rgba(17,24,39,.94)', color: '#fff', font: '600 15px/1.3 system-ui', padding: '9px 16px', borderRadius: '999px', boxShadow: '0 4px 14px rgba(0,0,0,.3)', maxWidth: '70%', textAlign: 'center', opacity: 0, transition: 'opacity .3s' });
    document.body.appendChild(cap);
    const dot = document.createElement('div'); dot.id = 'demo-cursor';
    Object.assign(dot.style, { position: 'fixed', zIndex: 99999, width: '18px', height: '18px', borderRadius: '50%', background: 'rgba(220,38,38,.6)', border: '2px solid #fff', pointerEvents: 'none', transform: 'translate(-50%,-50%)', left: '-50px', top: '-50px', transition: 'left .35s ease, top .35s ease' });
    document.body.appendChild(dot);
  });
}
async function caption(text, ms = 2300) {
  log('CAPTION', text);
  await page.evaluate((t) => { const c = document.getElementById('demo-caption'); c.textContent = t; c.style.opacity = t ? '1' : '0'; }, text);
  await pause(ms);
}
async function point(locator) {
  await locator.scrollIntoViewIfNeeded();
  const box = await locator.boundingBox();
  if (box) await page.evaluate(([x, y]) => { const d = document.getElementById('demo-cursor'); d.style.left = x + 'px'; d.style.top = y + 'px'; }, [box.x + box.width / 2, box.y + box.height / 2]);
  await pause(650);
}
// The bot is done when the newest message stopped changing (its progress line is edited into the reply).
async function settled(since) {
  const started = Date.now();
  while ((await lastText()) === since && Date.now() - started < 90_000) await pause(500);
  let previous = '', same = 0;
  while (same < 8 && Date.now() - started < 120_000) {
    const now = await lastText();
    const working = /Thinking|Searching|Working|Looking|…$|\.\.\.$/.test(now.slice(-40));
    same = now === previous && !working ? same + 1 : 0; previous = now; await pause(500);
  }
  await pause(1200);
}
async function say(text) {
  log('SAY', text);
  const before = await lastText();
  const box = page.locator('[data-qa="message_input"] [contenteditable="true"]').first();
  await point(box); await box.click();
  await box.pressSequentially(text, { delay: 26 });
  await pause(350); await page.keyboard.press('Enter');
  // Wait for a message that is not my own, then for it to stop changing.
  const started = Date.now();
  while (Date.now() - started < 90_000) { const now = await lastText(); if (now !== before && !now.endsWith(text)) break; await pause(400); }
  await settled('');
}
async function until(done, lines) {
  for (let step = 0; step < 8; step++) {
    log('REPLY', (await lastText()).slice(0, 230));
    const pane = page.locator('[data-qa="message_pane"], .p-message_pane').first();
    const confirm = pane.getByRole('button', { name: /^Confirm/ }).last();
    if (await confirm.count()) {
      await pause(2500); await point(confirm); const before = await lastText(); await confirm.click(); log('CLICK confirm');
      await page.getByText(done).last().waitFor({ timeout: 60_000 }); await pause(3200); return;
    }
    const choose = pane.getByRole('button', { name: 'Choose' }).first();
    if (await choose.count()) { await pause(2000); await point(choose); const before = await lastText(); await choose.click(); log('CLICK choose'); await pause(1500); await settled(before); continue; }
    if (!lines.length) throw new Error('script ran out of lines');
    await say(lines.shift());
  }
  throw new Error('no confirmation after 8 steps');
}

try {
  await page.goto(DM);
  await page.locator('[data-qa="message_input"] [contenteditable="true"]').first().waitFor({ timeout: 60_000 });
  await pause(5000); await overlay();
  const banner = page.getByRole('button', { name: /close|dismiss/i }).last();
  if (await banner.count()) await banner.click().catch(() => {});
  if (MODE === 'prep') {
    await say('new');
    await say('Cancel my Tel Aviv to Budapest trip');
    await until(/Your trip is cancelled/, ['Yes, cancel it']);
    await say('new');
    log('PREP done');
  } else {
    await caption('Slack: a direct message with the bot, through the real Slack API', 2800);
    await caption('Same assistant, same rules. A DM is one private conversation per user.', 2600);
    await say('I need a flight from Tel Aviv to Budapest on December 10 and back on December 13. No hotel.');
    await caption('Block Kit cards with native buttons');
    await until(/Your trip is booked/, ['The first one', 'Yes, propose the trip']);
    await caption('Confirm is a button handled by code, exactly as on the web', 3200);
    await caption('', 600);
  }
} catch (error) {
  log('FAILED', error.message.split('\n')[0]);
  await page.screenshot({ path: 'out-slack-failed.png' });
  process.exitCode = 1;
} finally {
  const video = page.video();
  await context.close();
  if (video) log('VIDEO', await video.path());
}
