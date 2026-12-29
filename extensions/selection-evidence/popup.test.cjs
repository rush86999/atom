'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const { URL: NodeURL } = require('node:url');

const POPUP_SOURCE = fs.readFileSync(path.join(__dirname, 'popup.js'), 'utf8');
const NO_SELECTION_MESSAGE =
  'No text is selected in the active tab. Select some text, then choose Preview selection again.';
const ELEMENT_IDS = [
  'previewButton',
  'errorMessage',
  'statusMessage',
  'previewSection',
  'previewCount',
  'previewTitle',
  'previewUrl',
  'previewText',
  'previewCapturedAt',
  'truncationNotice',
  'saveButton',
];

class FakeBlob {
  constructor(parts, options = {}) {
    this.parts = parts.map((part) => String(part));
    this.type = options.type || '';
  }

  text() {
    return this.parts.join('');
  }
}

class FakeElement {
  constructor(id, tagName) {
    this.id = id;
    this.tagName = String(tagName || 'DIV').toUpperCase();
    this.textContent = '';
    this.hidden = false;
    this.disabled = false;
    this.href = '';
    this.download = '';
    this.dateTime = '';
    this.attributes = new Map();
    this.listeners = new Map();
    this.children = [];
    this.parentNode = null;
    this.ownerDocument = null;
    this.onActivate = null;
  }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  dispatchEvent(type) {
    let result;
    for (const listener of this.listeners.get(type) || []) {
      result = listener({ type, currentTarget: this, target: this });
    }
    return result;
  }

  click() {
    if (this.tagName === 'A') {
      if (this.onActivate) this.onActivate(this);
      return undefined;
    }
    return this.dispatchEvent('click');
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name === 'datetime') this.dateTime = String(value);
  }

  removeAttribute(name) {
    this.attributes.delete(name);
    if (name === 'datetime') this.dateTime = '';
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  hasAttribute(name) {
    return this.attributes.has(name);
  }

  appendChild(child) {
    if (child.parentNode) child.remove();
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  remove() {
    if (!this.parentNode) return;
    const index = this.parentNode.children.indexOf(this);
    if (index !== -1) this.parentNode.children.splice(index, 1);
    this.parentNode = null;
  }

  focus() {
    if (this.ownerDocument) this.ownerDocument.activeElement = this;
  }
}

function createPopupHarness() {
  const elements = new Map();
  const downloads = [];
  const scheduledTimers = [];
  const objectUrls = new Map();
  const revokedUrls = [];
  let objectUrlCounter = 0;

  class PopupURL extends NodeURL {}
  PopupURL.createObjectURL = (blob) => {
    const url = `blob:popup-test-${++objectUrlCounter}`;
    objectUrls.set(url, blob);
    return url;
  };
  PopupURL.revokeObjectURL = (url) => {
    revokedUrls.push(url);
    objectUrls.delete(url);
  };

  const documentDouble = {
    title: '',
    activeElement: null,
    body: new FakeElement('body', 'BODY'),
    documentElement: new FakeElement('html', 'HTML'),
    getElementById(id) {
      return elements.get(id) || null;
    },
    createElement(tagName) {
      const element = new FakeElement('', tagName);
      element.ownerDocument = documentDouble;
      if (String(tagName).toLowerCase() === 'a') {
        element.onActivate = (anchor) => {
          downloads.push({
            href: anchor.href,
            filename: anchor.download,
            blob: objectUrls.get(anchor.href),
            hidden: anchor.hidden,
            attachedToBody: anchor.parentNode === documentDouble.body,
          });
        };
      }
      return element;
    },
  };
  documentDouble.body.ownerDocument = documentDouble;
  documentDouble.documentElement.ownerDocument = documentDouble;

  for (const id of ELEMENT_IDS) {
    const tagName = id.endsWith('Button') ? 'BUTTON' : 'DIV';
    const element = new FakeElement(id, tagName);
    element.ownerDocument = documentDouble;
    elements.set(id, element);
  }
  elements.get('previewSection').hidden = true;
  elements.get('errorMessage').hidden = true;
  elements.get('statusMessage').hidden = true;
  elements.get('truncationNotice').hidden = true;
  elements.get('saveButton').disabled = true;

  const locationDouble = { href: '', origin: '', pathname: '' };
  const windowDouble = {
    setTimeout(callback, delay) {
      scheduledTimers.push({ callback, delay });
      return scheduledTimers.length;
    },
    getSelection() {
      return { toString: () => String(harness.page.selection ?? '') };
    },
  };

  let harness;
  function syncPage() {
    const page = harness.page;
    documentDouble.title = page.title;
    locationDouble.href = page.url;
    let parsed = null;
    try {
      parsed = new NodeURL(page.url);
    } catch (error) {
      parsed = null;
    }
    locationDouble.origin = parsed ? parsed.origin : 'null';
    locationDouble.pathname = parsed ? parsed.pathname : '';
  }

  const chromeDouble = {
    tabs: {
      query: async () => (harness.activeTab ? [harness.activeTab] : []),
    },
    scripting: {
      executeScript: async ({ target, func }) => {
        if (!target || typeof target.tabId !== 'number') {
          throw new Error('Expected a tab target.');
        }
        if (typeof func !== 'function') {
          throw new Error('Expected the page capture function.');
        }
        syncPage();
        return [{ result: func() }];
      },
    },
  };

  const context = vm.createContext({
    console,
    URL: PopupURL,
    Blob: FakeBlob,
    chrome: chromeDouble,
    document: documentDouble,
    location: locationDouble,
    window: windowDouble,
  });

  const ui = {};
  for (const id of ELEMENT_IDS) ui[id] = elements.get(id);

  harness = {
    activeTab: null,
    page: { url: '', title: '', selection: '' },
    ui,
    downloads,
    scheduledTimers,
    objectUrls,
    revokedUrls,
    setTab(tab, page = {}) {
      this.activeTab = tab;
      this.page = {
        url: page.url ?? tab.url ?? '',
        title: page.title ?? '',
        selection: page.selection ?? '',
      };
      syncPage();
    },
    preview() {
      return this.ui.previewButton.dispatchEvent('click');
    },
    save() {
      this.ui.saveButton.dispatchEvent('click');
    },
  };

  vm.runInContext(POPUP_SOURCE, context, {
    filename: path.join(__dirname, 'popup.js'),
  });
  return harness;
}

test('removes userinfo, query, and hash from the captured URL', async () => {
  const harness = createPopupHarness();
  const rawUrl =
    'https://alice:super-secret@example.com:8443/private/report?token=abc123#section-2';
  harness.setTab(
    { id: 7, url: rawUrl },
    {
      title: 'Quarterly report',
      selection: 'Approved passage for capture.',
    },
  );

  await harness.preview();

  const sourceUrl = 'https://example.com:8443/private/report';
  assert.equal(harness.ui.errorMessage.hidden, true);
  assert.equal(harness.ui.previewSection.hidden, false);
  assert.equal(harness.ui.previewTitle.textContent, 'Quarterly report');
  assert.equal(harness.ui.previewUrl.textContent, sourceUrl);
  assert.equal(harness.ui.previewText.textContent, 'Approved passage for capture.');
  assert.equal(harness.ui.saveButton.disabled, false);

  harness.save();

  assert.equal(harness.downloads.length, 1);
  const download = harness.downloads[0];
  assert.equal(download.attachedToBody, true);
  assert.equal(download.hidden, true);
  assert.match(download.filename, /^selection-evidence-\d{8}T\d{6}Z\.txt$/);
  assert.equal(download.blob.type, 'text/plain;charset=utf-8');
  const evidence = download.blob.text();
  assert.ok(evidence.includes(`Source URL: ${sourceUrl}\n`));
  assert.ok(evidence.includes('\nApproved passage for capture.\n'));
  assert.equal(evidence.includes('alice'), false);
  assert.equal(evidence.includes('super-secret'), false);
  assert.equal(evidence.includes('token='), false);
  assert.equal(evidence.includes('abc123'), false);
  assert.equal(evidence.includes('#section-2'), false);
});

test('shows the no-selection error instead of capturing page content', async () => {
  const harness = createPopupHarness();
  harness.setTab(
    { id: 8, url: 'https://example.com/article?draft=1#notes' },
    { title: 'Article without a selection', selection: '' },
  );

  await harness.preview();

  assert.equal(harness.ui.errorMessage.hidden, false);
  assert.equal(harness.ui.errorMessage.textContent, NO_SELECTION_MESSAGE);
  assert.equal(harness.ui.statusMessage.hidden, true);
  assert.equal(harness.ui.previewSection.hidden, true);
  assert.equal(harness.ui.previewText.textContent, '');
  assert.equal(harness.ui.saveButton.disabled, true);

  harness.save();
  assert.equal(harness.downloads.length, 0);
});

test('counts the 12,000-code-point limit in Unicode code points', async () => {
  const harness = createPopupHarness();
  const exactLimit = `${'😀'.repeat(6000)}${'a'.repeat(6000)}`;
  assert.equal(Array.from(exactLimit).length, 12000);
  assert.equal(exactLimit.length, 18000);
  harness.setTab(
    { id: 21, url: 'https://example.com/unicode?x=1#y' },
    { title: 'Unicode boundary', selection: exactLimit },
  );

  await harness.preview();

  assert.equal(harness.ui.errorMessage.hidden, true);
  assert.equal(harness.ui.previewText.textContent, exactLimit);
  assert.equal(harness.ui.previewCount.textContent, '12,000 characters');
  assert.equal(harness.ui.truncationNotice.hidden, true);
  assert.equal(
    harness.ui.statusMessage.textContent,
    'Preview ready. Review the details before saving.',
  );

  harness.save();

  const evidence = harness.downloads[0].blob.text();
  assert.ok(evidence.includes('Selection truncated: No\n'));
  assert.ok(evidence.includes(`\n${exactLimit}\n----- END SELECTED TEXT -----\n`));
});

test('drops only code points beyond 12,000 and marks the export truncated', async () => {
  const harness = createPopupHarness();
  const retained = `${'😀'.repeat(6000)}${'a'.repeat(6000)}`;
  const overflow = `${retained}🚀`;
  assert.equal(Array.from(overflow).length, 12001);
  harness.setTab(
    { id: 22, url: 'https://example.com/unicode' },
    { title: 'Unicode overflow', selection: overflow },
  );

  await harness.preview();

  assert.equal(harness.ui.errorMessage.hidden, true);
  assert.equal(harness.ui.previewText.textContent, retained);
  assert.equal(harness.ui.previewCount.textContent, '12,000 characters');
  assert.equal(harness.ui.truncationNotice.hidden, false);
  assert.equal(
    harness.ui.statusMessage.textContent,
    'Preview ready. Truncated at 12,000 characters.',
  );

  harness.save();

  const evidence = harness.downloads[0].blob.text();
  assert.ok(evidence.includes('Selection truncated: Yes\n'));
  assert.ok(evidence.includes(`\n${retained}\n----- END SELECTED TEXT -----\n`));
  assert.equal(evidence.includes('🚀'), false);
});

test('keeps and exports the preview snapshot after the active tab changes', async () => {
  const harness = createPopupHarness();
  const firstSelection = 'First captured passage 😀';
  harness.setTab(
    { id: 10, url: 'https://first.example/report?session=private#top' },
    {
      title: 'First captured page',
      selection: firstSelection,
    },
  );

  await harness.preview();

  const capturedAt = harness.ui.previewCapturedAt.dateTime;
  const capturedAtText = harness.ui.previewCapturedAt.textContent;
  const capturedCount = `${Array.from(firstSelection).length} characters`;
  assert.match(capturedAt, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
  assert.equal(harness.ui.previewTitle.textContent, 'First captured page');
  assert.equal(
    harness.ui.previewUrl.textContent,
    'https://first.example/report',
  );
  assert.equal(harness.ui.previewText.textContent, firstSelection);
  assert.equal(harness.ui.previewCount.textContent, capturedCount);

  harness.setTab(
    { id: 99, url: 'https://second.example/other?session=changed#bottom' },
    {
      title: 'Second page after tab change',
      selection: 'Second selection should not be exported.',
    },
  );

  assert.equal(harness.ui.previewTitle.textContent, 'First captured page');
  assert.equal(
    harness.ui.previewUrl.textContent,
    'https://first.example/report',
  );
  assert.equal(harness.ui.previewText.textContent, firstSelection);
  assert.equal(harness.ui.previewCount.textContent, capturedCount);
  assert.equal(harness.ui.previewCapturedAt.dateTime, capturedAt);
  assert.equal(harness.ui.previewCapturedAt.textContent, capturedAtText);

  harness.save();

  assert.equal(harness.downloads.length, 1);
  const evidence = harness.downloads[0].blob.text();
  assert.ok(evidence.includes('Title: First captured page\n'));
  assert.ok(evidence.includes('Source URL: https://first.example/report\n'));
  assert.ok(evidence.includes(`Captured at (UTC): ${capturedAt}\n`));
  assert.ok(
    evidence.includes(`\n${firstSelection}\n----- END SELECTED TEXT -----\n`),
  );
  assert.equal(evidence.includes('Second page after tab change'), false);
  assert.equal(evidence.includes('second.example'), false);
  assert.equal(
    evidence.includes('Second selection should not be exported.'),
    false,
  );
});
