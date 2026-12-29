'use strict';

const MAX_SELECTION_CHARS = 12000;
const OBJECT_URL_LIFETIME_MS = 1000;

const MESSAGES = Object.freeze({
  noActiveTab: 'No active tab was found. Open an http:// or https:// page and try again.',
  noTabUrl: "Couldn't read the active tab's address. Reopen the popup from the extension icon and try again.",
  nonWebPage: "This page can't be captured. Open an http:// or https:// page and try again.",
  noSelection: 'No text is selected in the active tab. Select some text, then choose Preview selection again.',
  unexpectedResult: 'Chrome returned no selection data. Reload the page and try again.',
  blocked: 'Chrome blocked access to this page. Open a regular http:// or https:// page and try again.',
  tabChanged: 'The active tab changed or closed. Reopen the popup and try again.',
  captureFailed: "Couldn't read the selection from this page. Reload the tab and try again.",
  downloadFailed: "Couldn't start the download. Check that downloads are allowed, then try again."
});

const ui = {
  previewButton: document.getElementById('previewButton'),
  errorMessage: document.getElementById('errorMessage'),
  statusMessage: document.getElementById('statusMessage'),
  previewSection: document.getElementById('previewSection'),
  previewCount: document.getElementById('previewCount'),
  previewTitle: document.getElementById('previewTitle'),
  previewUrl: document.getElementById('previewUrl'),
  previewText: document.getElementById('previewText'),
  previewCapturedAt: document.getElementById('previewCapturedAt'),
  truncationNotice: document.getElementById('truncationNotice'),
  saveButton: document.getElementById('saveButton')
};

let capture = null;
let isCapturing = false;

class CaptureError extends Error {
  constructor(message) {
    super(message);
    this.name = 'CaptureError';
  }
}

function init() {
  ui.previewButton.addEventListener('click', handlePreview);
  ui.saveButton.addEventListener('click', handleSave);
}

async function getActiveTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return Array.isArray(tabs) ? tabs[0] : null;
}

async function handlePreview() {
  if (isCapturing) {
    return;
  }

  const restoreFocus = document.activeElement === ui.previewButton;
  isCapturing = true;
  setCaptureBusy(true);
  clearPreview();
  hideError();
  showStatus('Reading the selected text...');

  try {
    const tab = await getActiveTab();

    if (!tab || typeof tab.id !== 'number') {
      throw new CaptureError(MESSAGES.noActiveTab);
    }

    if (typeof tab.url !== 'string' || tab.url.length === 0) {
      throw new CaptureError(MESSAGES.noTabUrl);
    }

    if (!parseHttpUrl(tab.url)) {
      throw new CaptureError(MESSAGES.nonWebPage);
    }

    const results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: captureSelectionFromPage
    });

    const result = Array.isArray(results) && results[0] ? results[0].result : null;

    if (!result || typeof result !== 'object') {
      throw new CaptureError(MESSAGES.unexpectedResult);
    }

    const capturedUrl = parseHttpUrl(result.url);

    if (!capturedUrl) {
      throw new CaptureError(MESSAGES.nonWebPage);
    }

    if (typeof result.text !== 'string' || result.text.length === 0) {
      throw new CaptureError(MESSAGES.noSelection);
    }

    capture = {
      title: typeof result.title === 'string' ? result.title : '',
      sourceUrl: formatSourceUrl(capturedUrl.href),
      text: result.text,
      charCount: Array.from(result.text).length,
      truncated: result.truncated === true,
      capturedAt: new Date().toISOString()
    };

    renderPreview(capture);
    showStatus(
      capture.truncated
        ? 'Preview ready. Truncated at 12,000 characters.'
        : 'Preview ready. Review the details before saving.'
    );
  } catch (error) {
    clearPreview();
    hideStatus();
    showError(toUserMessage(error));
  } finally {
    isCapturing = false;
    setCaptureBusy(false);

    const active = document.activeElement;
    if (restoreFocus && (!active || active === document.body || active === document.documentElement)) {
      ui.previewButton.focus();
    }
  }
}

function handleSave() {
  if (!capture) {
    return;
  }

  const sourceUrl = formatSourceUrl(capture.sourceUrl);

  if (!sourceUrl) {
    hideStatus();
    showError(MESSAGES.nonWebPage);
    return;
  }

  const filename = buildFilename(capture.capturedAt);
  const contents = buildEvidenceText(capture, sourceUrl);

  try {
    downloadText(filename, contents);
  } catch (error) {
    hideStatus();
    showError(MESSAGES.downloadFailed);
    return;
  }

  hideError();
  showStatus(`Download started: ${filename}`);
}

function renderPreview(currentCapture) {
  ui.previewCount.textContent = formatCharacterCount(currentCapture.charCount);
  ui.previewTitle.textContent = getDisplayTitle(currentCapture);
  ui.previewUrl.textContent = currentCapture.sourceUrl;
  ui.previewText.textContent = currentCapture.text;
  ui.previewCapturedAt.dateTime = currentCapture.capturedAt;
  ui.previewCapturedAt.textContent = formatUtcForDisplay(currentCapture.capturedAt);
  ui.truncationNotice.hidden = !currentCapture.truncated;
  ui.saveButton.disabled = false;
  ui.previewSection.hidden = false;
}

function clearPreview() {
  capture = null;
  ui.previewSection.hidden = true;
  ui.previewTitle.textContent = '';
  ui.previewUrl.textContent = '';
  ui.previewText.textContent = '';
  ui.previewCount.textContent = '';
  ui.previewCapturedAt.textContent = '';
  ui.previewCapturedAt.removeAttribute('datetime');
  ui.truncationNotice.hidden = true;
  ui.saveButton.disabled = true;
}

function setCaptureBusy(busy) {
  ui.previewButton.disabled = busy;

  if (busy) {
    ui.previewButton.setAttribute('aria-busy', 'true');
  } else {
    ui.previewButton.removeAttribute('aria-busy');
  }
}

function showError(message) {
  ui.errorMessage.textContent = message;
  ui.errorMessage.hidden = false;
}

function hideError() {
  ui.errorMessage.textContent = '';
  ui.errorMessage.hidden = true;
}

function showStatus(message) {
  ui.statusMessage.textContent = message;
  ui.statusMessage.hidden = false;
}

function hideStatus() {
  ui.statusMessage.textContent = '';
  ui.statusMessage.hidden = true;
}

function parseHttpUrl(value) {
  if (typeof value !== 'string' || value.length === 0) {
    return null;
  }

  let parsed;

  try {
    parsed = new URL(value);
  } catch (error) {
    return null;
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return null;
  }

  return parsed;
}

// Keep only the origin and path. Credentials, query strings, and fragments
// never enter the captured snapshot, preview, or exported file.
function formatSourceUrl(rawUrl) {
  const parsed = parseHttpUrl(rawUrl);

  if (!parsed) {
    return '';
  }

  return `${parsed.origin}${parsed.pathname}`;
}

function getDisplayTitle(currentCapture) {
  return currentCapture.title.trim().length > 0 ? currentCapture.title : '(untitled page)';
}

function formatCharacterCount(count) {
  const formatted = count.toLocaleString('en-US');
  return `${formatted} ${count === 1 ? 'character' : 'characters'}`;
}

function formatUtcForDisplay(isoTimestamp) {
  const date = new Date(isoTimestamp);

  if (Number.isNaN(date.getTime())) {
    return isoTimestamp;
  }

  return `${date.toISOString().slice(0, 19).replace('T', ' ')} UTC`;
}

function buildFilename(isoTimestamp) {
  const stamp = isoTimestamp.replace(/[-:]/g, '').replace(/\.\d{3}Z$/, 'Z');
  return `selection-evidence-${stamp}.txt`;
}

function buildEvidenceText(currentCapture, sourceUrl) {
  const limit = MAX_SELECTION_CHARS.toLocaleString('en-US');

  return [
    `Title: ${getDisplayTitle(currentCapture)}`,
    `Source URL: ${sourceUrl}`,
    `Captured at (UTC): ${currentCapture.capturedAt}`,
    `Selection limit: ${limit} characters`,
    `Selection truncated: ${currentCapture.truncated ? 'Yes' : 'No'}`,
    '',
    '----- BEGIN SELECTED TEXT -----',
    currentCapture.text,
    '----- END SELECTED TEXT -----',
    ''
  ].join('\n');
}

function downloadText(filename, text) {
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.hidden = true;
  document.body.appendChild(anchor);

  try {
    anchor.click();
  } finally {
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), OBJECT_URL_LIFETIME_MS);
  }
}

function toUserMessage(error) {
  if (error instanceof CaptureError) {
    return error.message;
  }

  const detail = error && typeof error.message === 'string' ? error.message : '';

  if (/cannot access|cannot be scripted|extensions gallery|permission/i.test(detail)) {
    return MESSAGES.blocked;
  }

  if (/no tab with id|tab was closed|frame .* removed|message port closed/i.test(detail)) {
    return MESSAGES.tabChanged;
  }

  return MESSAGES.captureFailed;
}

// Runs in the active tab's top-level frame. It must stay self-contained so
// chrome.scripting can serialize it; it reads only the current selection and
// page metadata, never the full document body.
function captureSelectionFromPage() {
  const MAX_CHARS = 12000;
  let rawText = '';

  const selection = window.getSelection();
  if (selection) {
    rawText = selection.toString();
  }

  let text = '';
  let count = 0;
  let truncated = false;

  for (const character of rawText) {
    if (count === MAX_CHARS) {
      truncated = true;
      break;
    }

    text += character;
    count += 1;
  }

  let sourceUrl = '';

  try {
    const parsed = new URL(location.href);

    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      sourceUrl = `${parsed.origin}${parsed.pathname}`;
    }
  } catch (error) {
    sourceUrl = '';
  }

  if (
    !sourceUrl &&
    typeof location.origin === 'string' &&
    (location.origin.startsWith('http://') || location.origin.startsWith('https://')) &&
    typeof location.pathname === 'string'
  ) {
    sourceUrl = `${location.origin}${location.pathname}`;
  }

  return {
    title: typeof document.title === 'string' ? document.title : '',
    url: sourceUrl,
    text,
    truncated
  };
}

init();
