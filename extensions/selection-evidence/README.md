# Selection Evidence

A minimal Chrome Manifest V3 popup for a user-authorized evidence capture fallback. It previews only the text the user has selected in the active web tab, reduces the page URL to its origin and path, then saves that preview as a local `.txt` file. The user manually attaches the file in **Atom Assignments → Upload an authorized source**.

The extension uses plain HTML, CSS, and JavaScript. There is no build step, no external dependency, and no remote request.

## Use

1. Open an `http://` or `https://` page in Chrome.
2. Select text with the mouse or keyboard.
3. Click the **Selection Evidence** toolbar icon.
4. Click **Preview selection**.
5. Review **Title**, **URL**, and **Selected text**, along with the capture time and any truncation warning.
6. Click **Save evidence**.
7. In Atom Assignments, open **Upload an authorized source** and attach the downloaded `.txt` file yourself.

The popup has two actions: **Preview selection** and **Save evidence**. Preview and save use the snapshot taken when **Preview selection** succeeds. Click **Preview selection** again after changing the selection or page. If no text is selected, the popup shows an error; it does not fall back to the page body or to a focused form control.

## File format

The download is named `selection-evidence-<UTC timestamp>.txt`, for example `selection-evidence-20261229T123456Z.txt`. It is plain UTF-8 text:

```text
Title: Example page
Source URL: https://example.com/article
Captured at (UTC): 2026-12-29T12:34:56.789Z
Selection limit: 12,000 characters
Selection truncated: No

----- BEGIN SELECTED TEXT -----
The exact selected text appears here.
----- END SELECTED TEXT -----
```

The selected text is copied without rewording or markup. It is capped at 12,000 Unicode code points. If truncation occurs, the preview displays a warning and the file records `Selection truncated: Yes`.

At capture, the URL is reduced to its origin plus path. Userinfo, `?query`, and `#fragment` are removed before the snapshot is stored, so they never appear in the preview or the file. There is no option to include them. An empty page title is shown as `(untitled page)`.

## Permissions and data flow

| Permission | Purpose |
| --- | --- |
| `activeTab` | Grants temporary access to the active tab only after the user clicks the extension icon. Used to read the tab's URL and inject the capture function. |
| `scripting` | Runs a self-contained function in the active tab's top-level frame when **Preview selection** is clicked. It reads `document.title`, reduces the page URL to its origin and path, and returns the text from `window.getSelection()`. |

There are no host permissions and no other permissions. The extension has no background service worker, storage, cookies, network requests, remotely hosted code, analytics, or ambient page access. **Save evidence** creates a local Blob URL and triggers an anchor download, so the `downloads` permission is not needed. The object URL is revoked one second after the click. Nothing is sent to Atom or any other destination.

`activeTab` access lasts only for the current page visit and is revoked when the tab navigates or closes. See the Chrome documentation: https://developer.chrome.com/docs/extensions/develop/concepts/activeTab.

The saved file is a user-controlled capture, not an independent audit. The extension does not authenticate the page, prove that the passage appeared there, or submit anything to Atom.

## Unpacked install for development

1. Keep `manifest.json`, `popup.html`, `popup.js`, `popup.css`, and `README.md` together in one folder.
2. In Chrome, open `chrome://extensions`.
3. Enable **Developer mode**.
4. Click **Load unpacked** and select that folder.
5. Optional: pin **Selection Evidence** from the extensions menu for quicker access.
6. After editing files, click the reload icon on the extension's card, then close and reopen the popup.

No install command, package manager, or build step is required. The downloaded `.txt` file is the only output.

## Tests

Run the popup tests from this folder with Node's built-in test runner. No install or build step is needed:

```sh
node --test popup.test.cjs
```

The tests run the actual `popup.js` in a Node `vm` with browser doubles. They do not launch Chrome or make network requests.

## Handoff to Atom Assignments

The extension does not connect to Atom. The handoff is intentionally manual:

1. Click **Save evidence** and wait for the status message confirming the download started.
2. Find the file in the folder configured in Chrome's download settings (usually `Downloads`).
3. Open **Atom Assignments → Upload an authorized source**.
4. Attach the saved `.txt` file and complete any steps required there.

The extension cannot see Atom, track the upload, or confirm acceptance. If Chrome asks where to save files, choose a location you can access from the upload dialog.

## Limitations

- Only `http://` and `https://` pages are accepted. Non-web URLs such as `chrome://`, `about:`, `file:`, and extension pages are rejected before injection. Chrome may also block scripting on some `http(s)` pages; the popup shows an access error in that case.
- Capture is limited to the top-level document. Text selected inside embedded iframes is not read.
- Only a current text selection is captured. There is no full-page or full-document fallback, OCR, image capture, or PDF text extraction.
- Capture uses only `window.getSelection()`. There is no fallback to a focused form control's value, so only text exposed by that API is read.
- The 12,000-character cap counts Unicode code points. Content beyond the cap is dropped after the warning; the file does not include the remainder.
- The preview and file contain plain text only: no page images, formatting, links, markup, cookies, or DOM snapshot.
- The title and the URL's origin and path come from the page at capture time and can be changed by the page or by navigation. The capture time is the computer's local clock expressed in UTC, not a trusted timestamp.
- URL stripping applies to the URL metadata only; the selected passage itself is never edited.
- Preview state is not stored. Closing the popup or reloading the extension discards it.
- The extension does not attach, upload, or submit anything to Atom Assignments, and it does not present the capture as independently authenticated.
