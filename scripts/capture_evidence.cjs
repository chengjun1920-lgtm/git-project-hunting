#!/usr/bin/env node
/* Capture up to three evidence screenshots and score visual/showcase quality. */

const fs = require('fs');
const path = require('path');
const { PNG } = require('pngjs');
const { chromium } = require('playwright');

const [url, evidenceDir, maxScreenshotsRaw = '3'] = process.argv.slice(2);
const maxScreenshots = Math.max(1, Math.min(Number(maxScreenshotsRaw) || 3, 3));

if (!url || !evidenceDir) {
  console.error('usage: capture_evidence.cjs <url> <evidence-dir> [maxScreenshots]');
  process.exit(2);
}

fs.mkdirSync(evidenceDir, { recursive: true });

const screenshotPath = (name) => path.join(evidenceDir, name);

async function safeCount(locator) {
  try {
    return await locator.count();
  } catch {
    return 0;
  }
}

async function safeClick(locator, timeout = 2500) {
  try {
    await locator.click({ timeout });
    return true;
  } catch {
    return false;
  }
}

async function closeOverlays(page, actions) {
  await page.keyboard.press('Escape').catch(() => {});
  const closeTargets = [
    page.getByRole('button', { name: /close|dismiss|cancel|×|x/i }).first(),
    page.locator('button[aria-label*="close" i]').first(),
    page.locator('[role="dialog"] button').filter({ hasText: /×|close|cancel/i }).first(),
  ];
  for (const target of closeTargets) {
    if ((await safeCount(target)) > 0 && (await safeClick(target, 1200))) {
      actions.push('closed overlay');
      await page.waitForTimeout(500);
      break;
    }
  }
}

async function clickPrimaryStart(page, actions) {
  const patterns = [
    /start/i,
    /begin/i,
    /play/i,
    /launch/i,
    /enter/i,
    /run/i,
    /search/i,
    /try/i,
    /スタート/i,
    /開始/i,
  ];

  for (const pattern of patterns) {
    const button = page.getByRole('button', { name: pattern }).first();
    if ((await safeCount(button)) > 0 && (await safeClick(button))) {
      actions.push(`clicked button ${pattern}`);
      return true;
    }
  }

  for (const pattern of patterns) {
    const textTarget = page.getByText(pattern).first();
    if ((await safeCount(textTarget)) > 0 && (await safeClick(textTarget))) {
      actions.push(`clicked text ${pattern}`);
      return true;
    }
  }

  return false;
}

async function fillToolPrompt(page, actions) {
  const samplePrompt = 'Create a polished habit tracker with streaks, daily goals, and a small stats dashboard.';
  const fields = page.locator('textarea, input:not([type="hidden"]):not([type="password"])');
  const count = await safeCount(fields);

  for (let i = 0; i < count; i += 1) {
    const field = fields.nth(i);
    const meta = await field.evaluate((el) => {
      const input = /** @type {HTMLInputElement | HTMLTextAreaElement} */ (el);
      return {
        visible: !!(input.offsetWidth || input.offsetHeight || input.getClientRects().length),
        disabled: input.disabled,
        readonly: input.readOnly,
        placeholder: input.placeholder || '',
        name: input.name || '',
        aria: input.getAttribute('aria-label') || '',
      };
    }).catch(() => null);
    if (!meta || !meta.visible || meta.disabled || meta.readonly) continue;
    const label = `${meta.placeholder} ${meta.name} ${meta.aria}`.toLowerCase();
    if (/api|token|key|password|secret/.test(label)) continue;
    await field.fill(samplePrompt, { timeout: 2500 }).catch(() => {});
    actions.push('filled sample prompt');
    return true;
  }

  const promptChip = page.getByText(/habit tracker|pomodoro|recipe|expense|game|maze|dashboard/i).first();
  if ((await safeCount(promptChip)) > 0 && (await safeClick(promptChip))) {
    actions.push('clicked sample prompt chip');
    return true;
  }

  return false;
}

async function clickToolAction(page, actions) {
  const actionsRegex = /generate|create|build|run|preview|submit|go|send|try/i;
  const blockedRegex = /settings|download|deploy|delete|remove|close|cancel/i;
  const buttons = page.getByRole('button');
  const count = await safeCount(buttons);

  for (let i = 0; i < count; i += 1) {
    const button = buttons.nth(i);
    const text = await button.innerText({ timeout: 800 }).catch(() => '');
    if (actionsRegex.test(text) && !blockedRegex.test(text)) {
      if (await safeClick(button)) {
        actions.push(`clicked action ${text.trim()}`);
        return true;
      }
    }
  }
  return false;
}

async function collectDomSignals(page) {
  return await page.evaluate(() => {
    const text = document.body?.innerText || '';
    const lower = text.toLowerCase();
    const visibleDialogs = [...document.querySelectorAll('[role="dialog"], dialog, .modal')]
      .filter((el) => {
        const rect = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        return rect.width > 20 && rect.height > 20 && style.visibility !== 'hidden' && style.display !== 'none';
      }).length;
    const visibleCanvas = [...document.querySelectorAll('canvas')]
      .filter((el) => {
        const rect = el.getBoundingClientRect();
        return rect.width > 100 && rect.height > 100;
      }).length;
    const visibleImages = [...document.querySelectorAll('img, video')]
      .filter((el) => {
        const rect = el.getBoundingClientRect();
        return rect.width > 50 && rect.height > 50;
      }).length;
    return {
      title: document.title || '',
      textLength: text.length,
      visibleDialogs,
      visibleCanvas,
      visibleImages,
      buttonCount: document.querySelectorAll('button').length,
      inputCount: document.querySelectorAll('input, textarea, select').length,
      hasApiKeyText: /api key|token|secret|settings/.test(lower),
      hasErrorText: /404|not found|error|failed|exception|stack trace/.test(lower),
      hasGameText: /score|start|play|begin|wasd|move|dash|sprint|health|level|game/.test(lower),
      hasToolText: /generate|create|project|dashboard|settings|download|deploy|preview/.test(lower),
    };
  }).catch((error) => ({ error: String(error) }));
}

function imageStats(filePath) {
  const png = PNG.sync.read(fs.readFileSync(filePath));
  const { width, height, data } = png;
  const colors = new Set();
  let lumaSum = 0;
  let dark = 0;
  let light = 0;
  let edgeSum = 0;
  let edgeCount = 0;
  const stride = Math.max(1, Math.floor((width * height) / 160000));

  for (let y = 0; y < height; y += stride) {
    for (let x = 0; x < width; x += stride) {
      const idx = (width * y + x) << 2;
      const r = data[idx];
      const g = data[idx + 1];
      const b = data[idx + 2];
      const luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;
      lumaSum += luma;
      if (luma < 18) dark += 1;
      if (luma > 238) light += 1;
      colors.add(`${r >> 4},${g >> 4},${b >> 4}`);
      if (x + stride < width) {
        const idx2 = (width * y + x + stride) << 2;
        edgeSum += Math.abs(r - data[idx2]) + Math.abs(g - data[idx2 + 1]) + Math.abs(b - data[idx2 + 2]);
        edgeCount += 1;
      }
    }
  }

  const samples = Math.ceil(height / stride) * Math.ceil(width / stride);
  const meanLuma = lumaSum / samples;
  const edgeMean = edgeCount ? edgeSum / (edgeCount * 3) : 0;
  const darkRatio = dark / samples;
  const lightRatio = light / samples;
  const uniqueColors = colors.size;

  return {
    file: path.basename(filePath),
    width,
    height,
    bytes: fs.statSync(filePath).size,
    meanLuma: Number(meanLuma.toFixed(2)),
    darkRatio: Number(darkRatio.toFixed(4)),
    lightRatio: Number(lightRatio.toFixed(4)),
    edgeMean: Number(edgeMean.toFixed(2)),
    uniqueColors,
    blankLike: uniqueColors < 24 || darkRatio > 0.985 || lightRatio > 0.985,
  };
}

function diffStats(aPath, bPath) {
  const a = PNG.sync.read(fs.readFileSync(aPath));
  const b = PNG.sync.read(fs.readFileSync(bPath));
  if (a.width !== b.width || a.height !== b.height) return { changedRatio: 1, meanAbsDiff: 255 };
  const stride = Math.max(1, Math.floor((a.width * a.height) / 120000));
  let changed = 0;
  let total = 0;
  let diffSum = 0;
  for (let y = 0; y < a.height; y += stride) {
    for (let x = 0; x < a.width; x += stride) {
      const idx = (a.width * y + x) << 2;
      const diff = (
        Math.abs(a.data[idx] - b.data[idx]) +
        Math.abs(a.data[idx + 1] - b.data[idx + 1]) +
        Math.abs(a.data[idx + 2] - b.data[idx + 2])
      ) / 3;
      if (diff > 18) changed += 1;
      diffSum += diff;
      total += 1;
    }
  }
  return {
    changedRatio: Number((changed / total).toFixed(4)),
    meanAbsDiff: Number((diffSum / total).toFixed(2)),
  };
}

function scoreReport(domSignals, imageReports, diffs, actions) {
  const bestImage = imageReports
    .filter((item) => !item.blankLike)
    .sort((a, b) => (b.uniqueColors + b.edgeMean * 8 + b.bytes / 8000) - (a.uniqueColors + a.edgeMean * 8 + a.bytes / 8000))[0]
    || imageReports[0];
  const maxChange = Math.max(0, ...diffs.map((item) => item.changedRatio || 0));

  let score = 20;
  score += Math.min(24, Math.log2(Math.max(bestImage.uniqueColors, 1)) * 3);
  score += Math.min(18, bestImage.edgeMean / 2);
  score += Math.min(16, maxChange * 80);
  if (domSignals.visibleCanvas > 0) score += 14;
  if (domSignals.visibleImages > 0) score += 6;
  if (domSignals.hasGameText) score += 8;
  if (domSignals.hasToolText) score += 5;
  if (actions.length > 0) score += 5;

  const penalties = [];
  if (bestImage.blankLike) {
    score -= 35;
    penalties.push('blank-like screenshot');
  }
  if (domSignals.hasErrorText) {
    score -= 25;
    penalties.push('visible error text');
  }
  if (domSignals.visibleDialogs > 0 && domSignals.hasApiKeyText) {
    score -= 18;
    penalties.push('api/settings dialog visible');
  } else if (domSignals.hasApiKeyText && !domSignals.hasGameText) {
    score -= 8;
    penalties.push('api/settings-heavy page');
  }

  score = Math.max(0, Math.min(100, Math.round(score)));
  return {
    score,
    showcaseReady: score >= 55 && !bestImage.blankLike && !domSignals.hasErrorText,
    primaryScreenshot: bestImage.file,
    penalties,
  };
}

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  const actions = [];
  const consoleErrors = [];
  const failedRequests = [];

  page.on('console', (message) => {
    if (['error', 'warning'].includes(message.type())) {
      consoleErrors.push(`${message.type()}: ${message.text()}`.slice(0, 300));
    }
  });
  page.on('requestfailed', (request) => {
    failedRequests.push(`${request.method()} ${request.url()} ${request.failure()?.errorText || ''}`.slice(0, 300));
  });

  await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForTimeout(800);
  await closeOverlays(page, actions);

  const screenshotFiles = [];
  const take = async (filename) => {
    if (screenshotFiles.length >= maxScreenshots) return;
    const fullPath = screenshotPath(filename);
    await page.screenshot({ path: fullPath, fullPage: true });
    screenshotFiles.push(fullPath);
  };

  await take('01-initial.png');

  const clickedStart = await clickPrimaryStart(page, actions);
  if (!clickedStart) {
    await fillToolPrompt(page, actions);
    await clickToolAction(page, actions);
  }
  await page.waitForTimeout(clickedStart ? 2500 : 1200);
  await take('02-interaction.png');

  await page.mouse.move(900, 520).catch(() => {});
  await page.mouse.click(720, 450).catch(() => {});
  for (const key of ['KeyW', 'ArrowUp', 'Space']) {
    await page.keyboard.press(key).catch(() => {});
    await page.waitForTimeout(250);
  }
  await page.waitForTimeout(1200);
  await take('03-result.png');

  const domSignals = await collectDomSignals(page);
  await browser.close();

  const imageReports = screenshotFiles.map(imageStats);
  const diffs = [];
  for (let i = 1; i < screenshotFiles.length; i += 1) {
    diffs.push({ from: path.basename(screenshotFiles[i - 1]), to: path.basename(screenshotFiles[i]), ...diffStats(screenshotFiles[i - 1], screenshotFiles[i]) });
  }
  const scoring = scoreReport(domSignals, imageReports, diffs, actions);
  const report = {
    url,
    capturedAt: new Date().toISOString(),
    screenshots: screenshotFiles.map((file) => path.basename(file)),
    actions,
    domSignals,
    imageReports,
    diffs,
    consoleErrors: consoleErrors.slice(0, 20),
    failedRequests: failedRequests.slice(0, 20),
    ...scoring,
  };

  fs.writeFileSync(screenshotPath('report.json'), JSON.stringify(report, null, 2) + '\n');
  const primaryPath = screenshotPath('screenshot.png');
  fs.copyFileSync(screenshotPath(scoring.primaryScreenshot), primaryPath);
  console.log(JSON.stringify(report));
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
