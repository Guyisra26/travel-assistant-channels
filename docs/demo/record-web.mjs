// Drives the real live site in a real Chrome and records it. No mock: every reply comes from the deployed server.
import { chromium } from 'playwright-core';
const URL = 'https://travel-assistant-0kgd.onrender.com';
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, recordVideo: { dir: 'out', size: { width: 1280, height: 800 } } });
const page = await context.newPage();
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
const pause = (ms) => page.waitForTimeout(ms);

async function overlay() {
  await page.evaluate(() => {
    const cap = document.createElement('div'); cap.id = 'demo-caption';
    cap.style.cssText = 'position:fixed;left:50%;top:14px;transform:translateX(-50%);z-index:99999;background:rgba(17,24,39,.92);color:#fff;font:600 15px/1.3 system-ui;padding:9px 16px;border-radius:999px;box-shadow:0 4px 14px rgba(0,0,0,.25);max-width:80%;text-align:center;opacity:0;transition:opacity .3s';
    document.body.appendChild(cap);
    const dot = document.createElement('div'); dot.id = 'demo-cursor';
    dot.style.cssText = 'position:fixed;z-index:99999;width:18px;height:18px;border-radius:50%;background:rgba(220,38,38,.55);border:2px solid #fff;pointer-events:none;transform:translate(-50%,-50%);left:-50px;top:-50px;transition:left .35s ease,top .35s ease';
    document.body.appendChild(dot);
  });
}
async function caption(text, ms = 2200) {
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
const fresh = page.getByRole('button', { name: 'New conversation' });
async function idle() {
  await pause(700);
  await fresh.and(page.locator(':enabled')).waitFor({ timeout: 120_000 });
  await pause(400);
}
async function say(text) {
  log('SAY', text);
  const box = page.getByPlaceholder('Ask about flights or hotels');
  await point(box); await box.click();
  await box.pressSequentially(text, { delay: 26 });
  await pause(350);
  await page.keyboard.press('Enter');
  await idle();
  await pause(2200);
}
const lastReply = async () => (await page.locator('[role=log] > li').last().innerText()).replace(/\s+/g, ' ').slice(0, 220);
// After each reply: confirm a pending proposal, else choose the first live pick, else say the next scripted line.
async function until(done, lines) {
  for (let step = 0; step < 9; step++) {
    log('REPLY', await lastReply());
    const confirm = page.getByRole('button', { name: /^Confirm/ }).and(page.locator(':enabled')).last();
    if (await confirm.count()) {
      await pause(2500); await point(confirm); await confirm.click(); log('CLICK confirm');
      await page.getByText(done).last().waitFor({ timeout: 60_000 }); await idle(); await pause(3000);
      return;
    }
    const choose = page.getByRole('button', { name: 'Choose' }).and(page.locator(':enabled')).first();
    if (await choose.count()) { await pause(1800); await point(choose); await choose.click(); log('CLICK choose'); await idle(); await pause(2200); continue; }
    if (!lines.length) throw new Error('script ran out of lines');
    await say(lines.shift());
  }
  throw new Error('no confirmation after 9 steps');
}

try {
  await page.goto(URL); await overlay(); await idle();
  await caption('Web chat: the same assistant and backend as Slack', 2600);
  await caption('1. Plan a trip: real flights, one step per message');
  await say('I have a meeting in Budapest on December 11. Find me a flight from Tel Aviv on December 10.');
  await caption('Cards come from tool results; the model writes only the sentence');
  await until(/Your trip is booked/, ['I fly back on December 13', 'Yes, a hotel for those nights please', 'Please propose the trip']);
  await caption('Booked only after my click. The model can propose, never book.', 3000);

  await caption('2. A follow-up that needs context');
  await say('Actually, move my return flight one day later');
  await until(/Your flight is changed|Your trip is updated/, ['Keep the hotel as it is, change only the return flight', 'Yes, propose it']);
  await caption('It knew which trip and which flight: no route or date repeated', 3000);

  await caption('3. Failure: a tool cannot do what was asked');
  await say('Find me a flight to Atlantis next week');
  log('REPLY', await lastReply());
  await caption('3. Failure: the connection drops mid-conversation');
  await context.setOffline(true);
  const box = page.getByPlaceholder('Ask about flights or hotels');
  await point(box); await box.click(); await box.pressSequentially('Show my trips', { delay: 26 }); await page.keyboard.press('Enter');
  await pause(4500); log('OFFLINE', await lastReply());
  await caption('The message is kept and marked as failed, with a way forward', 3000);
  await context.setOffline(false);
  const retry = page.getByRole('button', { name: 'Try again' }).last();
  if (await retry.count()) { await point(retry); await retry.click(); log('CLICK try again'); await idle(); await pause(3500); log('REPLY', await lastReply()); }
  await caption('Back online: the same request goes through', 2500);
  await caption('', 600);
} catch (error) {
  log('FAILED', error.message);
  await page.screenshot({ path: 'out/failed.png' });
  process.exitCode = 1;
} finally {
  const video = page.video();
  await context.close(); await browser.close();
  log('VIDEO', await video.path());
}
