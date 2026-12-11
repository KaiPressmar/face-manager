'use strict';
// Shared guards for the Playwright browser workflows: console gate and layout assertions.
const assert = require('node:assert/strict');

// Console errors and warnings (React dev warnings arrive as console.error) fail the run, except for
// entries listed here. Every entry needs a regex, the GitHub issue that tracks it, and a reason.
// Remove an entry as soon as its issue is fixed; the suite then guards against regressions.
// `page` optionally limits an entry to page URLs matching the regex.
const KNOWN_CONSOLE_MESSAGES = [
  {
    pattern: /Encountered two children with the same key/, page: /#\/einstellungen/, issue: 298,
    reason: 'Settings page renders duplicate React keys (open since v0.29.0).',
  },
  {
    pattern: /Maximum update depth exceeded[\s\S]*ClusterList/, page: /#\/gesichter-pruefen\/person\/\d+\/korrigieren/, issue: 'unfiled',
    reason: 'ClusterList triggers a setState loop on the person correction page; found by this gate, no issue filed yet.',
  },
  // Messages the app itself logs for failures a flow provokes on purpose (mocked rejections).
  {
    pattern: /konnten nicht geladen werden: Error: (?:Testfehler|Test:)/, issue: 'n/a',
    reason: 'Flows reject requests deliberately and assert the resulting error notice.',
  },
];

// Mocked 4xx/5xx responses that flows provoke on purpose make Chromium log this generic line (its
// location is the request URL). Only HTTP status failures of the app's own API are exempt; anything
// else (network errors, other hosts, script/asset 404s) still fails.
function isExpectedHttpFailure(message) {
  const { url } = message.location();
  return /^Failed to load resource: the server responded with a status of [45]\d\d\b/.test(message.text())
    && /\/api\//.test(url || '');
}

function knownConsoleMessage(text, pageUrl) {
  return KNOWN_CONSOLE_MESSAGES.find((entry) => entry.pattern.test(text) && (!entry.page || entry.page.test(pageUrl)));
}

function attachConsoleGuard(page, errors) {
  page.on('console', (message) => {
    const type = message.type();
    if (type !== 'error' && type !== 'warning') return;
    const text = message.text();
    if (process.env.UI_SMOKE_CONSOLE_DEBUG) console.error(`CONSOLE ${type} ${page.url()} ${message.location().url} :: ${text.slice(0, 300)}`);
    if (isExpectedHttpFailure(message) || knownConsoleMessage(text, page.url())) return;
    const entry = `console ${type} at ${page.url()}: ${text.slice(0, 200).replace(/\s+/g, ' ')}`;
    if (!errors.includes(entry)) errors.push(entry);
  });
}

// Known layout defects that stay out of the failing set until fixed (same contract as above).
const KNOWN_LAYOUT_ISSUES = [
  {
    guard: 'hiddenPaneBleed', pattern: /^map: image\.gps-map__satellite /, issue: 295,
    reason: 'Satellite map <image> keeps visibility="visible" inside the hidden map pane and shows through other pages.',
  },
];

function knownLayoutIssue(guard, description) {
  return KNOWN_LAYOUT_ISSUES.find((entry) => entry.guard === guard && entry.pattern.test(description));
}

// No element inside an inactive workspace pane may be rendered: the pane is visibility:hidden, but a
// descendant that sets visibility:visible (for example an SVG <image>) shows through other pages (#295).
async function assertNoHiddenPaneBleed(page, context = 'page') {
  const bleeding = await page.evaluate(() => {
    const describe = (element) => {
      const id = element.id ? `#${element.id}` : '';
      const cls = typeof element.className === 'object' ? element.className.baseVal : element.className;
      return `${element.tagName.toLowerCase()}${id}${cls ? `.${String(cls).trim().split(/\s+/).join('.')}` : ''}`;
    };
    const found = [];
    for (const pane of document.querySelectorAll('.page-pane:not(.page-pane--active)')) {
      if (getComputedStyle(pane).visibility !== 'hidden') {
        found.push(`${pane.dataset.workspacePage || 'pane'}: pane itself is ${getComputedStyle(pane).visibility}`);
        continue;
      }
      for (const element of pane.querySelectorAll('*')) {
        const style = getComputedStyle(element);
        if (style.visibility !== 'visible' || style.display === 'none' || Number(style.opacity) === 0) continue;
        const rect = element.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) continue;
        found.push(`${pane.dataset.workspacePage || 'pane'}: ${describe(element)} is visible inside a hidden pane`);
      }
    }
    return found;
  });
  const unexpected = bleeding.filter((entry) => !knownLayoutIssue('hiddenPaneBleed', entry));
  assert.deepEqual(unexpected, [], `${context}: hidden workspace pane content is rendered: ${unexpected.slice(0, 5).join('; ')}`);
}

// Labels, tab names and counts must not be broken inside a word or number ("30.0 / 58"): no word may
// span several lines (except hyphenated words), and the element may not overflow its own box horizontally.
async function assertNoBrokenWords(page, selector, context = selector) {
  const broken = await page.evaluate((query) => {
    const found = [];
    for (const element of document.querySelectorAll(query)) {
      const box = element.getBoundingClientRect();
      if (box.width === 0 || box.height === 0 || getComputedStyle(element).visibility === 'hidden') continue;
      const label = (element.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 60);
      if (element.scrollWidth > element.clientWidth + 1 && getComputedStyle(element).display !== 'inline') {
        found.push(`"${label}" overflows its box (${element.scrollWidth}px > ${element.clientWidth}px)`);
      }
      // Deliberate hyphenation (hyphens:auto) may split long words; numbers and codes never may.
      const hyphenates = getComputedStyle(element).hyphens === 'auto';
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        for (const match of node.data.matchAll(/\S+/g)) {
          if (hyphenates && !/\d/.test(match[0])) continue;
          const range = document.createRange();
          range.setStart(node, match.index);
          range.setEnd(node, match.index + match[0].length);
          const lines = new Set([...range.getClientRects()].filter((rect) => rect.width > 0).map((rect) => Math.round(rect.top / 4)));
          if (lines.size > 1) found.push(`"${match[0]}" in "${label}" is broken across ${lines.size} lines`);
        }
      }
    }
    return found;
  }, selector);
  const unexpected = broken.filter((entry) => !knownLayoutIssue('brokenWords', entry));
  assert.deepEqual(unexpected, [], `${context}: text is broken mid-word: ${unexpected.slice(0, 5).join('; ')}`);
}

// The document must not scroll sideways. With widths, each viewport width is checked and the original
// viewport restored.
async function assertNoHorizontalOverflow(page, { widths = [], context = 'page' } = {}) {
  const original = page.viewportSize();
  const check = async (label) => {
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const { scrollWidth, innerWidth } = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
    }));
    assert.ok(scrollWidth <= innerWidth + 1, `${context}: document is ${scrollWidth}px wide in a ${innerWidth}px viewport${label}`);
  };
  try {
    for (const width of widths) {
      await page.setViewportSize({ width, height: original.height });
      await check(` (${width}px)`);
    }
    if (!widths.length) await check('');
  } finally {
    if (widths.length) await page.setViewportSize(original);
  }
}

module.exports = {
  KNOWN_CONSOLE_MESSAGES, KNOWN_LAYOUT_ISSUES,
  attachConsoleGuard, assertNoHiddenPaneBleed, assertNoBrokenWords, assertNoHorizontalOverflow,
};
