/**
 * CanvasPanel Component Tests (components/canvas/CanvasPanel.tsx)
 *
 * Tests verify the real CanvasPanel rendering + save + AI accessibility:
 * - renders nothing before any canvas message arrives
 * - canvas:update / canvas:present renders title, version, component badge
 *   and content for markdown/code/email/sheet/snapshot/browser_view
 * - action: "close" clears the canvas
 * - editing content marks unsaved changes; Save POSTs to /api/artifacts
 *   (create) or /api/artifacts/update (existing id) and shows "Synced to
 *   cloud" with the updated version
 * - email canvas: editable To/Subject + Send via /api/canvas/email/send
 *   (deterministic policy path); Save embeds metadata
 * - sheet canvas: editable cells, Add New Row, Save serializes the grid
 * - window.atom.canvas.getState() exposes the AI accessibility state for
 *   each canvas type (markdown/code/sheet/email) via the real
 *   useCanvasStateRegistration hook
 */
import React from 'react';
import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { rest } from 'msw';
import { server } from '@/tests/mocks/server';

jest.mock('@monaco-editor/react', () => ({
  __esModule: true,
  default: ({ value, onChange }: any) => (
    <textarea
      data-testid="canvas-editor"
      value={value}
      onChange={(e) => onChange?.(e.target.value)}
    />
  ),
}));

import { CanvasPanel } from '../CanvasPanel';

interface CanvasMessage {
  type: string;
  data?: any;
}

describe('CanvasPanel', () => {
  let savedArtifacts: any[];
  let savedCanvasPuts: any[];
  let alertSpy: jest.SpyInstance;

  beforeEach(() => {
    jest.clearAllMocks();
    savedArtifacts = [];
    savedCanvasPuts = [];
    delete (window as any).atom;

    server.resetHandlers();
    server.use(
      rest.post('/api/artifacts', async (req, res, ctx) => {
        savedArtifacts.push(req.body);
        return res(ctx.status(200), ctx.json({ id: 'art-new', version: 1 }));
      }),
      rest.post('/api/artifacts/update', async (req, res, ctx) => {
        savedArtifacts.push(req.body);
        return res(ctx.status(200), ctx.json({ id: (req.body as any).id, version: 9 }));
      }),
      // Email drafts persist via the canvas audit trail (what /canvas/{id}
      // reads) — not the legacy artifacts store.
      rest.put('*/api/canvas/:canvasId', async (req, res, ctx) => {
        savedCanvasPuts.push({ url: req.url.toString(), body: req.body });
        return res(ctx.status(200), ctx.json({ success: true, canvas_id: req.params.canvasId, verification: {status: 'verified', effect: 'committed'} }));
      }),
      // Address-book suggestions for the To/Cc autocomplete.
      rest.get('*/api/canvas/email/contacts', async (req, res, ctx) => {
        const q = String(req.url.searchParams.get('q') || '');
        const all = [
          { name: 'Mark Kellam', email: 'mark.kellam@example.com' },
          { name: 'Mary Kellner', email: 'mary.k@example.com' },
        ];
        return res(ctx.status(200), ctx.json({
          success: true,
          contacts: all.filter((c) => c.email.includes(q) || c.name.toLowerCase().includes(q.toLowerCase())),
          source: 'outlook',
        }));
      }),
      // Reply-thread resolution for the To auto-fill.
      rest.get('*/api/canvas/email/resolve-reply', async (req, res, ctx) => {
        const subject = String(req.url.searchParams.get('subject') || '');
        if (subject.startsWith('Re:')) {
          return res(ctx.status(200), ctx.json({
            success: true,
            to: 'Mark Kellam <mark@wfs.example>',
            cc: '',
            source: 'thread',
          }));
        }
        return res(ctx.status(200), ctx.json({ success: true, to: null, cc: '', source: null }));
      }),
      // Default signature: null unless a test overrides it.
      rest.get('*/api/canvas/email/signature', async (req, res, ctx) =>
        res(ctx.status(200), ctx.json({ success: true, signature: null, source: null }))),
      rest.put('*/api/canvas/email/signature', async (req, res, ctx) =>
        res(ctx.status(200), ctx.json({ success: true, signature: (req.body as any)?.signature ?? null, source: 'stored' })))
    );
  });

  afterEach(() => {
    alertSpy?.mockRestore();
  });

  const send = (msg: CanvasMessage) => {
    const { rerender } = render(<CanvasPanel lastMessage={null} />);
    rerender(<CanvasPanel lastMessage={msg} />);
    return rerender;
  };

  it('renders nothing until a canvas message arrives', () => {
    render(<CanvasPanel lastMessage={null} />);
    expect(document.body.textContent).toBe('');
  });

  it('renders a markdown canvas with title, version and content', async () => {
    send({
      type: 'canvas:present',
      data: {
        action: 'present',
        component: 'markdown',
        title: 'Release Notes',
        data: '**Hello** world',
        id: 'art-1',
        version: 3,
      },
    });

    expect(await screen.findByText('Release Notes')).toBeInTheDocument();
    expect(screen.getByText('v3')).toBeInTheDocument();
    // The type badge is a switcher button now — assert the stable testid
    // contract, not the label text (which carries the "▾" dropdown marker).
    expect(screen.getByTestId('canvas-type-markdown')).toHaveTextContent('markdown');
    expect(screen.getByTestId('canvas-editor')).toHaveValue('**Hello** world');
  });

  it('closes the canvas when the action is close', () => {
    const { rerender } = render(<CanvasPanel lastMessage={null} />);
    rerender(
      <CanvasPanel
        lastMessage={{
          type: 'canvas:update',
          data: { action: 'present', component: 'markdown', title: 'Doc', data: 'x', id: 'art-1' },
        }}
      />
    );
    expect(screen.getByText('Doc')).toBeInTheDocument();

    rerender(
      <CanvasPanel lastMessage={{ type: 'canvas:update', data: { action: 'close' } }} />
    );
    expect(screen.queryByText('Doc')).not.toBeInTheDocument();
  });

  it('editing content shows Save and POSTs a create artifact on save', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'markdown',
        title: 'Draft Doc',
        data: 'initial',
      },
    });

    const editor = await screen.findByTestId('canvas-editor');
    // no id → no "Saved" initially
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    expect(screen.queryByText('Save Changes')).not.toBeInTheDocument();

    fireEvent.change(editor, { target: { value: 'updated content' } });

    expect(await screen.findByText('Save Changes')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Save Changes'));

    await waitFor(() => expect(savedArtifacts).toHaveLength(1));
    expect(savedArtifacts[0]).toEqual({
      id: undefined,
      name: 'Draft Doc',
      type: 'markdown',
      content: 'updated content',
      session_id: undefined,
    });

    // save success → synced indicator with new version
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(screen.getByText('v1')).toBeInTheDocument();
  });

  it('PUTs string-body canvases to the canvas audit trail when the canvas already has an id', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'markdown',
        title: 'Existing Doc',
        data: 'v1 content',
        id: 'art-1',
        version: 2,
      },
    });

    // id present + no changes → synced indicator
    expect(await screen.findByText('Saved')).toBeInTheDocument();

    fireEvent.change(await screen.findByTestId('canvas-editor'), {
      target: { value: 'v2 content' },
    });
    fireEvent.click(await screen.findByText('Save Changes'));

    // Markdown bodies persist to the audit trail (what /canvas/{id} reads
    // and what the chat co-editor plans against) — the artifacts store is
    // invisible to both.
    await waitFor(() => expect(savedCanvasPuts).toHaveLength(1));
    expect(savedCanvasPuts[0].url).toContain('/api/canvas/art-1?canvas_type=markdown');
    expect(savedCanvasPuts[0].body).toBe('v2 content');
    expect(await screen.findByText('Saved')).toBeInTheDocument();
  });

  it('falls back to the legacy artifacts store when the audit PUT 404s', async () => {
    // state.id naming a legacy artifact (not a canvas) → 404 → the edit
    // must still persist somewhere rather than be dropped.
    server.use(
      rest.put('*/api/canvas/:canvasId', (req, res, ctx) => res(ctx.status(404)))
    );
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'markdown',
        title: 'Legacy Doc',
        data: 'legacy v1',
        id: 'art-legacy',
      },
    });
    fireEvent.change(await screen.findByTestId('canvas-editor'), {
      target: { value: 'legacy v2' },
    });
    fireEvent.click(await screen.findByText('Save Changes'));

    await waitFor(() => expect(savedArtifacts).toHaveLength(1));
    expect(savedArtifacts[0]).toMatchObject({ id: 'art-legacy', content: 'legacy v2' });
  });

  it('renders an email canvas with editable metadata and sends via the policy API', async () => {
    alertSpy = jest.spyOn(window, 'alert').mockImplementation(() => {});
    // Send is confirm-gated (the click authorizes the policy path), so the
    // dialog must be accepted; a declined confirm posts nothing.
    const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(true);
    const sentEmails: any[] = [];
    server.use(
      rest.post('*/api/canvas/email/send', async (req, res, ctx) => {
        sentEmails.push(req.body);
        return res(ctx.status(200), ctx.json({ success: true, status: 'sent' }));
      })
    );
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Follow-up',
        data: { content: 'Hi there' },
        metadata: { to: 'boss@corp.com', cc: 'audit@corp.com', subject: 'Q3 numbers' },
        id: 'mail-1',
        version: 1,
      },
    });

    expect(await screen.findByText('Follow-up')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('recipient@example.com')).toHaveValue('boss@corp.com');
    expect(screen.getByPlaceholderText('cc@example.com')).toHaveValue('audit@corp.com');
    expect(screen.getByPlaceholderText('Email Subject')).toHaveValue('Q3 numbers');

    fireEvent.change(screen.getByPlaceholderText('Email Subject'), {
      target: { value: 'Q3 numbers v2' },
    });
    fireEvent.click(screen.getByText('Send'));

    // Send now posts the composed email through the deterministic policy
    // endpoint instead of the old stub alert — behind an explicit confirm.
    await waitFor(() => expect(sentEmails).toHaveLength(1));
    expect(confirmSpy).toHaveBeenCalledWith('Send email to boss@corp.com\nCc: audit@corp.com?');
    expect(sentEmails[0]).toMatchObject({
      to: ['boss@corp.com'],
      cc: ['audit@corp.com'],
      subject: 'Q3 numbers v2',
      body: 'Hi there',
      canvas_id: 'mail-1',
    });

    // Declining the confirm dialog must not dispatch the send.
    sentEmails.length = 0;
    confirmSpy.mockReturnValue(false);
    fireEvent.click(screen.getByText('Send'));
    await waitFor(() => expect(confirmSpy).toHaveBeenCalledTimes(2));
    expect(sentEmails).toHaveLength(0);
    confirmSpy.mockReturnValue(true);

    // Save persists the composer state through the canvas audit trail.
    fireEvent.click(screen.getByText('Save Changes'));
    await waitFor(() => expect(savedCanvasPuts).toHaveLength(1));
    expect(savedCanvasPuts[0].url).toContain('/api/canvas/mail-1');
    expect(savedCanvasPuts[0].url).toContain('canvas_type=email');
    expect(savedCanvasPuts[0].body).toEqual({
      to: 'boss@corp.com',
      cc: 'audit@corp.com',
      subject: 'Q3 numbers v2',
      body: 'Hi there',
      content: 'Hi there',
    });
  });

  it('splits comma-separated recipients on send and requires at least one To', async () => {
    alertSpy = jest.spyOn(window, 'alert').mockImplementation(() => {});
    const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(true);
    const sentEmails: any[] = [];
    server.use(
      rest.post('*/api/canvas/email/send', async (req, res, ctx) => {
        sentEmails.push(req.body);
        return res(ctx.status(200), ctx.json({ success: true, status: 'sent' }));
      })
    );
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Multi',
        data: { content: 'Body text here.' },
        metadata: { to: '', cc: '', subject: 'S' },
        id: 'mail-2',
      },
    });

    // No recipients → guarded, nothing dispatched.
    await screen.findByText('Multi');
    fireEvent.click(screen.getByText('Send'));
    expect(alertSpy).toHaveBeenCalledWith('Add at least one recipient in the To field before sending.');
    expect(sentEmails).toHaveLength(0);

    fireEvent.change(screen.getByPlaceholderText('recipient@example.com'), {
      target: { value: 'a@x.com, b@x.com' },
    });
    fireEvent.change(screen.getByPlaceholderText('cc@example.com'), {
      target: { value: 'c@x.com,d@x.com' },
    });
    fireEvent.click(screen.getByText('Send'));
    await waitFor(() => expect(sentEmails).toHaveLength(1));
    expect(sentEmails[0].to).toEqual(['a@x.com', 'b@x.com']);
    expect(sentEmails[0].cc).toEqual(['c@x.com', 'd@x.com']);
    confirmSpy.mockRestore();
  });

  it('autocompletes To from the address book and keeps typed entries', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Autocomplete',
        data: { content: 'Body text here.' },
        metadata: { to: '', cc: '', subject: 'S' },
        id: 'mail-3',
      },
    });

    const toInput = await screen.findByPlaceholderText('recipient@example.com');
    fireEvent.change(toInput, { target: { value: 'mark' } });

    // Debounced lookup → suggestion list.
    const list = await screen.findByTestId('canvas-email-to-suggestions', {}, { timeout: 3000 });
    expect(list).toBeInTheDocument();
    fireEvent.click(screen.getByText('mark.kellam@example.com'));
    expect(toInput).toHaveValue('mark.kellam@example.com, ');

    // A second lookup on the next token excludes the already-added address.
    fireEvent.change(toInput, { target: { value: 'mark.kellam@example.com, mary' } });
    const list2 = await screen.findByTestId('canvas-email-to-suggestions', {}, { timeout: 3000 });
    expect(screen.getByText('mary.k@example.com')).toBeInTheDocument();
    expect(list2.textContent).not.toContain('mark.kellam@example.com');

    // Keyboard: Enter picks the highlighted option.
    fireEvent.keyDown(toInput, { key: 'Enter' });
    expect(toInput).toHaveValue('mark.kellam@example.com, mary.k@example.com, ');
  });

  it('renders a sheet canvas, edits a cell, adds a row, and saves the grid', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'sheet',
        title: 'Budget',
        data: [
          ['Revenue', '1000'],
          ['Costs', '400'],
        ],
        id: 'sheet-1',
      },
    });

    expect(await screen.findByText('Budget')).toBeInTheDocument();
    expect(screen.getByDisplayValue('Revenue')).toBeInTheDocument();
    expect(screen.getByDisplayValue('1000')).toBeInTheDocument();

    fireEvent.click(screen.getByText('+ Add New Row'));
    // 3 rows now
    const rows = document.querySelectorAll('tbody tr');
    expect(rows.length).toBe(4); // 3 data rows + add-row cell

    fireEvent.change(screen.getByDisplayValue('400'), { target: { value: '500' } });

    fireEvent.click(screen.getByText('Save Changes'));

    // The grid persists as its native rows array on the audit trail.
    await waitFor(() => expect(savedCanvasPuts).toHaveLength(1));
    expect(savedCanvasPuts[0].url).toContain('/api/canvas/sheet-1?canvas_type=sheet');
    expect(savedCanvasPuts[0].body).toEqual([
      ['Revenue', '1000'],
      ['Costs', '500'],
      ['', ''],
    ]);
  });

  it('renders a snapshot canvas with the state tree JSON', async () => {
    send({
      type: 'canvas:present',
      data: {
        action: 'present',
        component: 'snapshot',
        title: 'Screen grab',
        data: { timestamp: '2026-08-07T10:00:00.000Z', source: 'browser', state: { url: 'https://x' } },
      },
    });

    expect(await screen.findByText('State Tree')).toBeInTheDocument();
    expect(screen.getByText(/Captured:/)).toBeInTheDocument();
    expect(screen.getByText(/Source: browser/)).toBeInTheDocument();
    expect(screen.getByText(/"url": "https:\/\/x"/)).toBeInTheDocument();
  });

  it('renders a browser_view canvas with the url and connecting state', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'browser_view',
        title: 'Live page',
        data: { url: 'https://example.com' },
      },
    });

    expect(await screen.findByText('Live page')).toBeInTheDocument();
    expect(screen.getByText('https://example.com')).toBeInTheDocument();
    expect(screen.getByText('Connecting to remote browser...')).toBeInTheDocument();
  });

  it('registers AI accessibility state for markdown canvases', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'markdown',
        title: 'Doc',
        data: '**Bold** text',
        id: 'art-1',
      },
    });

    await waitFor(() => {
      const state = (window as any).atom.canvas.getState('art-1');
      expect(state).toMatchObject({
        type: 'generic',
        component: 'markdown',
        title: 'Doc',
        text: '**Bold** text',
      });
      expect(state.html).toContain('<strong>Bold</strong>');
    });
  });

  it('registers AI accessibility state for code canvases (eval mapped to code)', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'eval',
        title: 'script.py',
        data: { language: 'python', content: 'x = 1' },
        id: 'code-1',
      },
    });

    await waitFor(() => {
      expect((window as any).atom.canvas.getState('code-1')).toEqual({
        type: 'coding',
        language: 'python',
        code: 'x = 1',
        filename: 'script.py',
      });
    });
  });

  it('registers AI accessibility state for sheet canvases with live cell edits', async () => {
    const rerender = send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'sheet',
        title: 'Sheet1',
        data: [['a', 'b']],
        id: 'sheet-1',
      },
    });

    await waitFor(() => {
      expect((window as any).atom.canvas.getState('sheet-1')).toEqual({
        type: 'sheets',
        cells: [['a', 'b']],
        sheetName: 'Sheet1',
        activeCell: null,
      });
    });

    fireEvent.change(screen.getByDisplayValue('a'), { target: { value: 'zed' } });

    await waitFor(() => {
      const state = (window as any).atom.canvas.getState('sheet-1');
      expect(state.cells).toEqual([['zed', 'b']]);
    });

    // rerender with a new message must not crash the registration
    rerender(
      <CanvasPanel
        lastMessage={{ type: 'canvas:update', data: { action: 'close' } }}
      />
    );
    await act(async () => {});
    expect((window as any).atom.canvas.getState('sheet-1')).toBeNull();
  });

  it('registers AI accessibility state for email canvases', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Draft',
        data: { content: 'body text' },
        metadata: { to: 'a@b.c', cc: 'x@y.z', subject: 'Hi' },
        id: 'mail-1',
      },
    });

    await waitFor(() => {
      expect((window as any).atom.canvas.getState('mail-1')).toEqual({
        type: 'email',
        to: 'a@b.c',
        cc: 'x@y.z',
        subject: 'Hi',
        body: 'body text',
        draft: false,
      });
    });
  });

  it('closes the canvas when the X button is clicked', async () => {
    send({
      type: 'canvas:update',
      data: { action: 'present', component: 'markdown', title: 'Doc', data: 'x' },
    });
    expect(await screen.findByText('Doc')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Close canvas' }));
    expect(screen.queryByText('Doc')).not.toBeInTheDocument();
  });

  it('toggles preview mode for markdown canvases', async () => {
    send({
      type: 'canvas:update',
      data: { action: 'present', component: 'markdown', title: 'Doc', data: '**Bold** text' },
    });
    expect(await screen.findByText('Doc')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Preview Mode'));
    // rendered HTML via renderMarkdownSafe
    expect(screen.getByText('Bold')).toBeInTheDocument();
    expect(screen.queryByTestId('canvas-editor')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('Edit Mode'));
    expect(screen.getByTestId('canvas-editor')).toBeInTheDocument();
  });

  it('registers AI accessibility state for document canvases', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'document',
        title: 'Doc',
        data: 'body text',
        id: 'doc-1',
      },
    });

    await waitFor(() => {
      expect((window as any).atom.canvas.getState('doc-1')).toEqual({
        type: 'docs',
        title: 'Doc',
        format: 'docx',
        sections: [{ heading: 'Content', body: 'body text' }],
      });
    });
  });

  it('registers AI accessibility state for status_panel canvases', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'status_panel',
        title: 'Status',
        data: 'All systems go',
        id: 'st-1',
      },
    });

    await waitFor(() => {
      expect((window as any).atom.canvas.getState('st-1')).toEqual({
        type: 'generic',
        component: 'status_panel',
        title: 'Status',
        text: 'All systems go',
      });
    });
  });

  it('tracks email body edits in the AI accessibility state', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Draft',
        data: { content: 'body' },
        metadata: { to: 'a@b.c', subject: 'Hi' },
        id: 'mail-1',
      },
    });

    await waitFor(() => {
      expect((window as any).atom.canvas.getState('mail-1')).toMatchObject({
        type: 'email',
        body: 'body',
        draft: false,
      });
    });

    fireEvent.input(screen.getByTestId('canvas-email-body-editor'), {
      target: { innerHTML: 'body v2' },
    });

    await waitFor(() => {
      expect((window as any).atom.canvas.getState('mail-1')).toMatchObject({
        body: 'body v2',
        draft: true,
      });
    });
  });

  it('saves edited To/Cc metadata through the canvas audit trail', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Follow-up',
        data: { content: 'hi' },
        metadata: { to: 'old@corp.com', subject: 'Q3 numbers' },
        id: 'mail-2',
      },
    });

    expect(await screen.findByText('Follow-up')).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText('recipient@example.com'), {
      target: { value: 'new@corp.com' },
    });
    fireEvent.change(screen.getByPlaceholderText('cc@example.com'), {
      target: { value: 'audit@corp.com' },
    });
    fireEvent.click(screen.getByText('Save Changes'));

    await waitFor(() => expect(savedCanvasPuts).toHaveLength(1));
    expect(savedCanvasPuts[0].body).toEqual({
      to: 'new@corp.com',
      cc: 'audit@corp.com',
      subject: 'Q3 numbers',
      body: 'hi',
      content: 'hi',
    });
  });

  it('logs the error and re-enables Save when the artifact save fails', async () => {
    server.use(
      rest.post('/api/artifacts', (req, res, ctx) => res.networkError('boom'))
    );
    const errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});

    send({
      type: 'canvas:update',
      data: { action: 'present', component: 'markdown', title: 'Doc', data: 'x' },
    });
    const editor = await screen.findByTestId('canvas-editor');
    fireEvent.change(editor, { target: { value: 'y' } });
    fireEvent.click(await screen.findByText('Save Changes'));

    await waitFor(() => expect(errorSpy).toHaveBeenCalled());
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    expect(screen.getByText('Save Changes').closest('button')).not.toBeDisabled();

    errorSpy.mockRestore();
  });

  it('renders a browser_view canvas with a screenshot when provided', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'browser_view',
        title: 'Live page',
        data: { url: 'https://example.com', screenshot: 'aGVsbG8=' },
      },
    });

    expect(await screen.findByText('Live page')).toBeInTheDocument();
    const img = screen.getByAltText('Browser Snapshot');
    expect(img).toHaveAttribute('src', 'data:image/png;base64,aGVsbG8=');
    expect(screen.queryByText('Connecting to remote browser...')).not.toBeInTheDocument();
  });

  it('shows a no-data fallback for string components without data', async () => {
    send({
      type: 'canvas:update',
      data: { action: 'present', component: 'markdown', title: 'Doc' },
    });

    expect(await screen.findByText('No data to display')).toBeInTheDocument();
  });

  it('keeps the canvas open and unsynced when the save is rejected', async () => {
    server.use(
      rest.post('/api/artifacts', (req, res, ctx) => res(ctx.status(500), ctx.json({})))
    );

    send({
      type: 'canvas:update',
      data: { action: 'present', component: 'markdown', title: 'Doc', data: 'x' },
    });
    const editor = await screen.findByTestId('canvas-editor');
    fireEvent.change(editor, { target: { value: 'y' } });
    fireEvent.click(await screen.findByText('Save Changes'));

    await waitFor(() => expect(savedArtifacts).toHaveLength(0));
    expect(screen.getByText('Doc')).toBeInTheDocument();
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    // save button re-enabled after the rejected request
    await waitFor(() =>
      expect(screen.getByText('Save Changes').closest('button')).not.toBeDisabled()
    );
  });

  it('renders the custom fallback for unknown components with raw data', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'custom',
        title: 'Widget',
        data: { foo: 'bar' },
      },
    });

    expect(await screen.findByText('Custom Component: custom')).toBeInTheDocument();
    expect(screen.getByText('Rendering raw data payload')).toBeInTheDocument();
    expect(screen.getByText(/"foo": "bar"/)).toBeInTheDocument();
  });

  it('auto-fills To from the reply thread when a Re: draft has no recipient', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Reply draft',
        data: { content: 'Hi,' },
        metadata: { to: '', cc: '', subject: 'Re: Your Inquiry — WFS Ltd' },
        id: 'mail-reply',
      },
    });

    // To starts empty and gets filled from resolve-reply (async).
    const toInput = await screen.findByPlaceholderText('recipient@example.com');
    expect(toInput).toHaveValue('');
    await waitFor(() => expect(toInput).toHaveValue('Mark Kellam <mark@wfs.example>'), { timeout: 3000 });

    // The suggestion is not a user edit — the panel must not flip into
    // unsaved-changes mode on its own.
    expect(screen.queryByText('Save Changes')).not.toBeInTheDocument();
  });

  it('does not auto-fill for non-reply subjects or prefilled recipients', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Plain draft',
        data: { content: 'Hi,' },
        metadata: { to: 'already@set.example', cc: '', subject: 'New outreach' },
        id: 'mail-plain',
      },
    });

    const toInput = await screen.findByPlaceholderText('recipient@example.com');
    expect(toInput).toHaveValue('already@set.example');
    // No resolve-reply call flips the value after the mount settles.
    await act(async () => { await new Promise((r) => setTimeout(r, 400)); });
    expect(toInput).toHaveValue('already@set.example');
  });

  it('appends the default signature once when the body lacks a sign-off', async () => {
    server.use(
      rest.get('*/api/canvas/email/signature', async (req, res, ctx) =>
        res(ctx.status(200), ctx.json({
          success: true,
          signature: 'Best regards,\nRish Maniar\nBrennan Machinery Inc.',
          source: 'integration',
        })))
    );
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Sig draft',
        data: { content: 'Body without any closing.' },
        metadata: { to: '', cc: '', subject: 'Hello' },
        id: 'mail-sig',
      },
    });

    const editor = await screen.findByTestId('canvas-email-body-editor');
    await waitFor(() => expect(editor.innerHTML).toBe(
      'Body without any closing.<br><br>Best regards,<br>Rish Maniar<br>Brennan Machinery Inc.'
    ), { timeout: 3000 });
  });

  it('never double-appends when the body already carries a sign-off', async () => {
    server.use(
      rest.get('*/api/canvas/email/signature', async (req, res, ctx) =>
        res(ctx.status(200), ctx.json({
          success: true,
          signature: 'Best regards,\nRish Maniar',
          source: 'integration',
        })))
    );
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Already signed',
        data: { content: 'Body text.\n\nBest regards,\nAgent Typed\nBrennan Machinery Inc.' },
        metadata: { to: '', cc: '', subject: 'Hello' },
        id: 'mail-signed',
      },
    });

    const editor = await screen.findByTestId('canvas-email-body-editor');
    await act(async () => { await new Promise((r) => setTimeout(r, 600)); });
    expect(editor.innerHTML).toBe('Body text.<br><br>Best regards,<br>Agent Typed<br>Brennan Machinery Inc.');
  });

  it('edits and saves the default signature from the composer', async () => {
    server.use(
      rest.get('*/api/canvas/email/signature', async (req, res, ctx) =>
        res(ctx.status(200), ctx.json({ success: true, signature: 'Old sig', source: 'integration' })))
    );
    const savedSignatures: any[] = [];
    server.use(
      rest.put('*/api/canvas/email/signature', async (req, res, ctx) => {
        savedSignatures.push(req.body);
        return res(ctx.status(200), ctx.json({ success: true, source: 'stored' }));
      })
    );
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Sig edit',
        data: { content: 'Body.' },
        metadata: { to: '', cc: '', subject: 'S' },
        id: 'mail-sigedit',
      },
    });

    await screen.findByText('Sig edit');
    fireEvent.click(await screen.findByTestId('canvas-signature-button'));
    const sigEditor = await screen.findByTestId('canvas-signature-editor');
    // rich editor: contentEditable surface holding the sanitized signature HTML
    expect(sigEditor.innerHTML).toContain('Old sig');
    expect(screen.getByTestId('canvas-signature-source').textContent).toContain('Outlook sent mail');

    fireEvent.input(sigEditor, { target: { innerHTML: 'New sig<br>Line 2' } });
    fireEvent.click(screen.getByTestId('canvas-signature-save'));
    await waitFor(() => expect(savedSignatures).toEqual([{ signature: 'New sig<br>Line 2' }]));
  });

  it('Insert into email swaps the draft plain sign-off for the styled signature', async () => {
    server.use(
      rest.get('*/api/canvas/email/signature', async (req, res, ctx) =>
        res(ctx.status(200), ctx.json({ success: true, signature: '<strong><em>Rish M.</em></strong>', source: 'stored' })))
    );

    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'email',
        title: 'Sig swap',
        data: {
          to: '', cc: '', subject: 'S',
          body: 'Hi Mark,\n\nThanks for reaching out.\n\nBest regards,\nRish Maniar',
        },
        id: 'mail-sigswap',
      },
    });

    await screen.findByText('Sig swap');
    fireEvent.click(await screen.findByTestId('canvas-signature-button'));
    fireEvent.click(await screen.findByText('Insert into email'));

    // the draft's own plain sign-off is REPLACED by the styled signature —
    // insert used to be a silent no-op whenever the draft had any sign-off
    const bodyEditor = await screen.findByTestId('canvas-email-body-editor');
    await waitFor(() => {
      expect(bodyEditor.innerHTML).toBe(
        'Hi Mark,<br><br>Thanks for reaching out.<br><br><strong><em>Rish M.</em></strong>'
      );
    });
    expect(bodyEditor.innerHTML).not.toContain('Best regards,');
  });


  // ─── Auto-save ───

  it('autosaves edits after a typing pause without clicking Save', async () => {
    send({
      type: 'canvas:update',
      data: { action: 'present', component: 'markdown', title: 'Doc', data: 'original', id: 'art-42' },
    });

    fireEvent.change(await screen.findByTestId('canvas-editor'), {
      target: { value: 'typed more' },
    });

    // No manual click — the idle timer alone must persist the edit.
    await waitFor(() => expect(savedCanvasPuts).toHaveLength(1), { timeout: 6000 });
    expect(savedCanvasPuts[0].url).toContain('/api/canvas/art-42');
    expect(savedCanvasPuts[0].body).toBe('typed more');
    expect(await screen.findByText('Saved')).toBeInTheDocument();
  });

  it('ignores the WS echo of its own email save and keeps newer edits', async () => {
    const rerender = send({
      type: 'canvas:present',
      data: {
        action: 'present',
        component: 'email',
        title: 'Draft',
        data: { to: 'a@b.c', cc: '', subject: 'S', body: 'body v1' },
        id: 'can-echo',
        metadata: { to: 'a@b.c', cc: '', subject: 'S' },
      },
    });

    // Edit, then let the autosave fire (3s idle).
    fireEvent.input(await screen.findByTestId('canvas-email-body-editor'), {
      target: { innerHTML: 'body v2' },
    });
    await waitFor(() => expect(savedCanvasPuts).toHaveLength(1), { timeout: 6000 });
    expect(savedCanvasPuts[0].body.body).toBe('body v2');
    // "Saved" renders only after handleSave completed — i.e.
    // the echo-signature is recorded.
    await screen.findByText('Saved');

    // The user keeps typing past the save…
    fireEvent.input(screen.getByTestId('canvas-email-body-editor'), {
      target: { innerHTML: 'body v3' },
    });
    // …and the backend's WS broadcast of the v2 save arrives. Without the
    // echo-guard this would reset the composer to "body v2" and drop v3.
    rerender(
      <CanvasPanel
        lastMessage={{
          type: 'canvas:update',
          data: {
            action: 'update',
            canvas_id: 'can-echo',
            component: 'email',
            data: { to: 'a@b.c', cc: '', subject: 'S', body: 'body v2' },
          },
        }}
      />
    );
    expect(screen.getByTestId('canvas-email-body-editor').innerHTML).toBe('body v3');

    // The newer edit still autosaves afterwards.
    await waitFor(() => expect(savedCanvasPuts).toHaveLength(2), { timeout: 6000 });
    expect(savedCanvasPuts[1].body.body).toBe('body v3');
  });

  it('cancels the pending autosave when a fresh payload supersedes local edits', async () => {
    jest.useFakeTimers();
    try {
      const rerender = send({
        type: 'canvas:update',
        data: { action: 'present', component: 'markdown', title: 'Doc', data: 'user draft', id: 'art-7' },
      });
      fireEvent.change(screen.getByTestId('canvas-editor'), {
        target: { value: 'user edit' },
      });

      // The agent pushes a new version before the idle timer fires.
      rerender(
        <CanvasPanel
          lastMessage={{
            type: 'canvas:update',
            data: { action: 'update', canvas_id: 'art-7', component: 'markdown', data: 'agent rewrite' },
          }}
        />
      );

      await act(async () => {
        jest.advanceTimersByTime(10000);
      });
      // The stale timer must not have written the superseded local edit.
      expect(savedArtifacts).toHaveLength(0);
      expect(screen.getByTestId('canvas-editor')).toHaveValue('agent rewrite');
    } finally {
      jest.useRealTimers();
    }
  });

  it('opens a marker-only starter as an empty draft without idle Saved or export', async () => {
    const { rerender } = render(<CanvasPanel lastMessage={null} emptyTextStarter />);
    rerender(
      <CanvasPanel
        lastMessage={{
          type: 'canvas:update',
          data: {
            action: 'present',
            component: 'markdown',
            title: 'Goal brief',
            data: { goal_run_directive: 'Draft the brief' },
            id: 'goal-starter-1',
            version: 1,
          },
        }}
        emptyTextStarter
      />
    );

    const editor = await screen.findByTestId('canvas-editor');
    expect(editor).toHaveValue('');
    expect(screen.getByText('Goal brief')).toBeInTheDocument();
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    expect(screen.getByTestId('canvas-office-export')).toBeDisabled();
  });

  it('keeps an unrelated content object in starter mode instead of blanking it', async () => {
    const unrelated = { status: 'ready', note: 'incoming map' };
    const { rerender } = render(<CanvasPanel lastMessage={null} emptyTextStarter />);
    rerender(
      <CanvasPanel
        lastMessage={{
          type: 'canvas:update',
          data: {
            action: 'present',
            component: 'markdown',
            title: 'Goal brief',
            data: unrelated,
            id: 'goal-starter-unrelated',
            version: 1,
          },
        }}
        emptyTextStarter
      />
    );

    // Only the exact {goal_run_directive} marker may open blank — an
    // unrelated incoming map must keep its content instead of being dropped.
    const editor = await screen.findByTestId('canvas-editor');
    expect(editor).toHaveValue(JSON.stringify(unrelated, null, 2));
  });

  it('reports a confirmed starter save and restores normal starter behavior', async () => {
    const onEmptyStarterSaved = jest.fn();
    server.use(
      rest.put('*/api/canvas/:canvasId', async (req, res, ctx) => {
        savedCanvasPuts.push({ url: req.url.toString(), body: req.body });
        return res(ctx.status(200), ctx.json({
          success: true,
          canvas_id: req.params.canvasId,
          audit_id: 'rev-saved',
          revision_audit_id: 'rev-saved',
          verification: { status: 'verified', effect: 'committed' },
        }));
      }),
    );
    const lastMessage = {
      type: 'canvas:present',
      data: {
        action: 'present',
        component: 'markdown',
        title: 'Goal brief',
        data: { content: '' },
        id: 'goal-starter-2',
        version: 1,
        revision_audit_id: 'rev-prior',
      },
    };
    const { rerender } = render(
      <CanvasPanel
        lastMessage={null}
        emptyTextStarter
        onEmptyStarterSaved={onEmptyStarterSaved}
      />
    );
    rerender(
      <CanvasPanel
        lastMessage={lastMessage}
        emptyTextStarter
        onEmptyStarterSaved={onEmptyStarterSaved}
      />
    );

    const editor = await screen.findByTestId('canvas-editor');
    expect(editor).toHaveValue('');
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    expect(screen.getByTestId('canvas-office-export')).toBeDisabled();

    fireEvent.change(editor, { target: { value: 'Confirmed body' } });
    fireEvent.click(await screen.findByText('Save Changes'));

    await waitFor(() => expect(onEmptyStarterSaved).toHaveBeenCalledTimes(1));
    expect(onEmptyStarterSaved).toHaveBeenCalledWith({
      canvasId: 'goal-starter-2',
      content: 'Confirmed body',
      revision: 'rev-saved',
    });
    await waitFor(() =>
      expect(screen.getByTestId('canvas-office-export')).not.toBeDisabled()
    );
    expect(screen.getByText('Saved')).toBeInTheDocument();
  });

  it('suppresses stale Saved footer and version badge for file-backed Office canvases', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'office_word',
        title: 'Contract.docx',
        data: { format: 'docx', file_path: '/data/office/contract.docx', text: 'Clause one.' },
        id: 'office-1',
        version: 7,
      },
    });

    expect(await screen.findByDisplayValue('Clause one.')).toBeInTheDocument();
    expect(screen.getByText('Synced to file')).toBeInTheDocument();
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    expect(screen.queryByText('v7')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /history/i })).toBeInTheDocument();
  });

  it('keeps ordinary Saved footer and version badge for a file-less Office stub', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'office_word',
        title: 'Draft',
        data: { format: 'docx', text: 'Draft body' },
        id: 'office-stub-1',
        version: 2,
      },
    });

    expect(await screen.findByDisplayValue('Draft body')).toBeInTheDocument();
    expect(screen.getByText('Saved')).toBeInTheDocument();
    expect(screen.getByText('v2')).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// Extended coverage: chart canvases, data resolution branches, form component
// ---------------------------------------------------------------------------
describe('CanvasPanel (extended coverage)', () => {
  const send = (msg: any) => {
    const { rerender } = render(<CanvasPanel lastMessage={null} />);
    rerender(<CanvasPanel lastMessage={msg} />);
    return rerender;
  };

  const chartRow = { label: 'Jan', value: 10 };

  it('renders a line_chart canvas from a raw array payload with canvas title', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'line_chart',
        title: 'Growth',
        data: [chartRow, { label: 'Feb', value: 20 }],
        id: 'line-1',
      },
    });

    // The chart title renders twice: header badge + chart canvas title,
    // proving resolveChartTitle fell through to the canvas title.
    expect((await screen.findAllByText('Growth')).length).toBeGreaterThan(1);
  });

  it('renders a bar_chart canvas from a {content: [...]} payload with embedded title', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'bar_chart',
        title: 'Ignored Canvas Title',
        data: { content: [chartRow, { label: 'Feb', value: 5 }], title: 'Embedded Title' },
        id: 'bar-1',
      },
    });

    // embedded data.title wins over the canvas title
    expect((await screen.findAllByText('Embedded Title')).length).toBeGreaterThan(0);
    // the header badge still shows the canvas title
    expect(screen.getByText('Ignored Canvas Title')).toBeInTheDocument();
  });

  it('renders a pie_chart canvas from a {data: [...]} payload', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'pie_chart',
        title: 'Split',
        data: { data: [{ name: 'A', value: 1 }, { name: 'B', value: 2 }] },
        id: 'pie-1',
      },
    });

    expect((await screen.findAllByText('Split')).length).toBeGreaterThan(0);
  });

  it('renders a chart title from a nested content.title', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'bar_chart',
        data: { content: { title: 'Nested Title', data: [chartRow] } },
        id: 'bar-2',
      },
    });

    expect(await screen.findByText('Nested Title')).toBeInTheDocument();
  });

  let submittedForms: any[] = [];

  it('renders a form canvas from a {content: {schema}} payload and submits it', async () => {
    submittedForms = [];
    server.use(
      rest.post('*/api/canvas/submit', (req, res, ctx) => {
        submittedForms.push(req.body);
        return res(ctx.status(200), ctx.json({ success: true }));
      })
    );

    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'form',
        title: 'Survey',
        data: {
          content: {
            title: 'Embedded Survey',
            schema: { fields: [{ name: 'q1', label: 'Question 1', type: 'text' }] },
          },
        },
        id: 'form-1',
      },
    });

    expect(await screen.findByText('Embedded Survey')).toBeInTheDocument();
    expect(screen.getByText('Question 1')).toBeInTheDocument();

    // submitting the form POSTs to /api/canvas/submit via the panel's
    // onSubmit handler
    const input = screen.getByLabelText(/Question 1/i);
    fireEvent.change(input, { target: { value: 'answer 1' } });
    fireEvent.click(screen.getByRole('button', { name: /submit/i }));
    await waitFor(() => {
      expect(submittedForms).toHaveLength(1);
    });
    expect(submittedForms[0]).toMatchObject({ canvas_id: 'form-1' });
  });

  it('logs and rethrows when the form submission fails', async () => {
    server.use(
      rest.post('*/api/canvas/submit', (req, res) => res.networkError('down'))
    );
    const errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});

    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'form',
        title: 'Broken',
        data: { fields: [{ name: 'q', label: 'Q', type: 'text', required: false }] },
        id: 'form-3',
      },
    });

    const input = await screen.findByLabelText(/Q/i);
    fireEvent.change(input, { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: /submit/i }));

    await waitFor(() => {
      expect(errorSpy).toHaveBeenCalledWith('Form submission failed:', expect.anything());
    });
    errorSpy.mockRestore();
  });

  it('renders a form canvas from a top-level fields array', async () => {
    send({
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'form',
        title: 'Signup',
        data: { fields: [{ name: 'email', label: 'Email', type: 'email' }] },
        id: 'form-2',
      },
    });

    expect((await screen.findAllByText('Signup')).length).toBeGreaterThan(0);
    expect(screen.getByText('Email')).toBeInTheDocument();
  });

  it('shows the no-data fallback for chart canvases without data', async () => {
    send({
      type: 'canvas:update',
      data: { action: 'present', component: 'line_chart', title: 'Empty' },
    });

    expect(await screen.findByText('No data to display')).toBeInTheDocument();
  });

  it('downloads the exact saved document after flushing dirty edits', async () => {
    const exportCalls: any[] = [];
    let saveCalls = 0;
    server.use(
      rest.put('*/api/canvas/:canvasId', (req, res, ctx) => {
        saveCalls += 1;
        return res(ctx.status(200), ctx.json({
          success: true,
          canvas_id: req.params.canvasId,
          verification: { status: 'verified', effect: 'committed' },
        }));
      }),
      rest.get('*/api/canvas/:canvasId/export/office', (req, res, ctx) => {
        exportCalls.push({
          canvasId: req.params.canvasId,
          format: req.url.searchParams.get('format'),
          expected: req.url.searchParams.get('expected_audit_id'),
        });
        return res(
          ctx.status(200),
          ctx.set('Content-Disposition', 'attachment; filename="spec.docx"'),
          ctx.set('Content-Type', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
          ctx.body('docx-bytes'),
        );
      }),
    );
    const createObjectURL = jest.fn(() => 'blob:docx');
    const revokeObjectURL = jest.fn();
    Object.defineProperty(window.URL, 'createObjectURL', {
      configurable: true, value: createObjectURL,
    });
    Object.defineProperty(window.URL, 'revokeObjectURL', {
      configurable: true, value: revokeObjectURL,
    });
    let downloadedName = '';
    const clickSpy = jest
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(function (this: HTMLAnchorElement) {
        downloadedName = this.download;
      });
    send({
      type: 'canvas:present',
      data: {
        action: 'present',
        component: 'document',
        title: 'Spec',
        data: '# Original',
        id: 'doc-1',
        version: 1,
      },
    });
    const editor = await screen.findByTestId('canvas-editor');
    fireEvent.change(editor, { target: { value: '# Saved edit' } });
    fireEvent.click(screen.getByTestId('canvas-office-export'));

    await waitFor(() => {
      expect(saveCalls).toBe(1);
    }, { timeout: 5000 });
    await waitFor(() => {
      expect(exportCalls).toHaveLength(1);
    }, { timeout: 5000 });
    expect(exportCalls[0]).toMatchObject({
      canvasId: 'doc-1', format: 'docx',
    });
    expect(downloadedName).toBe('spec.docx');
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:docx');
    clickSpy.mockRestore();
  });

  it('refuses download when the save is not confirmed', async () => {
    let exportCalls = 0;
    server.use(
      rest.put('*/api/canvas/:canvasId', (req, res, ctx) =>
        res(ctx.status(500), ctx.json({ detail: 'save failed' }))),
      rest.get('*/api/canvas/:canvasId/export/office', (req, res, ctx) => {
        exportCalls += 1;
        return res(ctx.status(200), ctx.body('should-not-download'));
      }),
    );
    send({
      type: 'canvas:present',
      data: {
        action: 'present', component: 'document', title: 'Spec',
        data: '# Original', id: 'doc-2', version: 1,
      },
    });
    const editor = await screen.findByTestId('canvas-editor');
    fireEvent.change(editor, { target: { value: '# Unsaved edit' } });
    fireEvent.click(screen.getByTestId('canvas-office-export'));

    await waitFor(() => {
      expect(screen.getByTestId('canvas-office-export-error')).toHaveTextContent(
        /save is not confirmed/i,
      );
    });
    expect(exportCalls).toBe(0);
  });

  it('offers PPTX download for a saved Slide outline canvas', async () => {
    const exportCalls: any[] = [];
    server.use(
      rest.get('*/api/canvas/:canvasId/export/office', (req, res, ctx) => {
        exportCalls.push({
          format: req.url.searchParams.get('format'),
          canvasId: req.params.canvasId,
        });
        return res(ctx.status(200), ctx.body('pptx-bytes'));
      }),
    );
    const createObjectURL = jest.fn(() => 'blob:pptx');
    Object.defineProperty(window.URL, 'createObjectURL', {
      configurable: true, value: createObjectURL,
    });
    const clickSpy = jest
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    send({
      type: 'canvas:present',
      data: {
        action: 'present',
        component: 'markdown',
        title: 'Deck',
        data: 'Slide 1: Intro\n- One\nNotes: note',
        id: 'deck-1',
        version: 1,
      },
    });
    const button = await screen.findByTestId('canvas-office-export');
    expect(button).toHaveTextContent('Download PPTX');
    fireEvent.click(button);
    await waitFor(() => expect(exportCalls).toHaveLength(1));
    expect(exportCalls[0]).toEqual({ format: 'pptx', canvasId: 'deck-1' });
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    clickSpy.mockRestore();
  });
});

// ---------------------------------------------------------------------------
// Immutable training-session document snapshots
// ---------------------------------------------------------------------------
describe('CanvasPanel (training session snapshot)', () => {
  const snapshot = {
    type: 'training_session',
    session_id: 'sess-42',
    student: { name: 'Avery Quinn', tier: 'platinum' },
    domain: 'Welding',
    mentor: 'Jordan Lee',
    objective: 'Complete the safety certification.',
    tasks: ['Read the safety brief', 'Complete the practice weld', 'Submit the assessment'],
    materials: 'Safety brief (PDF)\nPractice plate',
    completed: true,
    performance_score: 98,
    confidence: 0.97,
  };

  const send = (data: any) => {
    const message = {
      type: 'canvas:update',
      data: {
        action: 'present',
        component: 'document',
        title: 'Training session',
        data,
        id: 'session-doc-1',
        version: 4,
      },
    };
    const { rerender } = render(<CanvasPanel lastMessage={null} />);
    rerender(<CanvasPanel lastMessage={message} />);
    return rerender;
  };

  it('renders the original lesson as a readable accessible read-only document', async () => {
    send(snapshot);

    expect(await screen.findByRole('heading', { name: 'Original training plan' })).toBeInTheDocument();
    expect(screen.getByText('Avery Quinn')).toBeInTheDocument();
    expect(screen.getByText('Welding')).toBeInTheDocument();
    expect(screen.getByText('Jordan Lee')).toBeInTheDocument();
    expect(screen.getByText('Complete the safety certification.')).toBeInTheDocument();
    expect(screen.getByText('sess-42')).toBeInTheDocument();
    expect(screen.getByText(/Safety brief \(PDF\)/)).toBeInTheDocument();
    expect(screen.getByText(/Training tab/)).toBeInTheDocument();
    expect(screen.getByText(/current evidence/)).toBeInTheDocument();
    expect(screen.getByText(/supervisor feedback/)).toBeInTheDocument();

    const tasks = screen.getByRole('list', { name: 'Tasks' });
    expect(tasks.tagName).toBe('OL');
    expect(tasks.querySelectorAll('li')).toHaveLength(3);
    expect(Array.from(tasks.querySelectorAll('li')).map((li) => li.textContent)).toEqual(snapshot.tasks);
  });

  it('renders materials arrays with valid strings and skips non-string entries', async () => {
    send({
      ...snapshot,
      materials: ['Safety brief (PDF)', { url: 'unsafe' }, '', '   ', 'Practice plate'],
    });
    await screen.findByText('Original training plan');

    expect(screen.getByText(/Safety brief \(PDF\)/)).toBeInTheDocument();
    expect(screen.getByText(/Practice plate/)).toBeInTheDocument();
    expect(screen.queryByText(/unsafe/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\[object Object\]/)).not.toBeInTheDocument();
  });

  it('never shows stale completion, score, tier, or confidence as current', async () => {
    send(snapshot);
    await screen.findByText('Original training plan');

    expect(screen.queryByText(/completed/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/performance_score/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/platinum/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/98/)).not.toBeInTheDocument();
    expect(screen.queryByText(/0\.97/)).not.toBeInTheDocument();
    expect(screen.queryByText(/confidence/i)).not.toBeInTheDocument();
  });

  it('renders no editor and hides preview/export actions for the snapshot only', async () => {
    send(snapshot);
    await screen.findByText('Original training plan');

    expect(screen.queryByTestId('canvas-editor')).not.toBeInTheDocument();
    expect(screen.queryByText('Preview Mode')).not.toBeInTheDocument();
    expect(screen.queryByTestId('canvas-office-export')).not.toBeInTheDocument();
    expect(screen.queryByText('Download DOCX')).not.toBeInTheDocument();
    expect(screen.queryByText('Download PPTX')).not.toBeInTheDocument();
    expect(screen.queryByText('Save Changes')).not.toBeInTheDocument();
  });

  it('skips malformed lesson fields instead of dumping raw JSON', async () => {
    send({
      ...snapshot,
      tasks: ['Valid task', { nested: 'unsafe' }],
      materials: { url: 'unsafe' },
      objective: { text: 'unsafe' },
    });
    await screen.findByText('Original training plan');

    expect(screen.getByText('Valid task')).toBeInTheDocument();
    expect(screen.queryByText(/nested/)).not.toBeInTheDocument();
    expect(screen.queryByText(/unsafe/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\{/)).not.toBeInTheDocument();
  });

  it('still renders ordinary document canvases with the editor and export controls', async () => {
    send('# Lesson notes');

    expect(await screen.findByTestId('canvas-editor')).toHaveValue('# Lesson notes');
    expect(screen.getByText('Preview Mode')).toBeInTheDocument();
    expect(screen.getByTestId('canvas-office-export')).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// Empty standalone mini_app blueprint
// ---------------------------------------------------------------------------
describe('CanvasPanel (empty mini_app blueprint)', () => {
  const send = (component: string, data: any, title = 'Mini app') => {
    const message = {
      type: 'canvas:present',
      data: { action: 'present', component, title, data, id: 'mini-1', version: 1 },
    };
    const { rerender } = render(<CanvasPanel lastMessage={null} />);
    rerender(<CanvasPanel lastMessage={message} />);
    return rerender;
  };

  it('shows a compact prompt instead of raw JSON for exactly {blocks: []}', async () => {
    send('mini_app', { blocks: [] });

    const prompt = await screen.findByTestId('canvas-mini-app-empty');
    expect(screen.getByRole('region', { name: 'Nothing here yet' })).toBe(prompt);
    expect(within(prompt).getByRole('heading', { name: 'Nothing here yet' })).toHaveClass('text-sm');
    const guidance = within(prompt).getByText(
      'Describe a change in Chat, or see Mini-App Harness below.',
    );
    expect(guidance).toHaveClass('text-sm');
    // The prompt is guidance only: no controls, links, or raw payload dump.
    expect(within(prompt).queryByRole('button')).not.toBeInTheDocument();
    expect(within(prompt).queryByRole('link')).not.toBeInTheDocument();
    expect(within(prompt).queryByRole('textbox')).not.toBeInTheDocument();
    expect(prompt.querySelector('pre')).toBeNull();
    expect(prompt.textContent).not.toContain('"blocks"');
    expect(prompt).toHaveClass('max-h-[150px]', 'overflow-hidden');
    expect(screen.queryByText('Custom Component: mini_app')).not.toBeInTheDocument();
    expect(screen.queryByText('Rendering raw data payload')).not.toBeInTheDocument();
    // Existing panel chrome is untouched.
    expect(screen.getByRole('button', { name: 'Close canvas' })).toBeInTheDocument();
  });

  const preservedPayloads: Array<[string, string, any, RegExp]> = [
    ['nonempty blocks', 'mini_app', { blocks: [{ type: 'text', value: 'Hello' }] }, /"type": "text"/],
    ['blocks plus an extra field', 'mini_app', { blocks: [], title: 'Keep me' }, /"title": "Keep me"/],
    ['nonempty blocks plus extra fields', 'mini_app', { blocks: [{ type: 'text' }], version: 2 }, /"version": 2/],
    ['a different component with empty blocks', 'custom_widget', { blocks: [] }, /"blocks": \[\]/],
    ['a non-array blocks value', 'mini_app', { blocks: null }, /"blocks": null/],
  ];

  it.each(preservedPayloads)('keeps the raw fallback for %s', async (_label, component, data, rawPattern) => {
    send(component, data);

    expect(await screen.findByText(`Custom Component: ${component}`)).toBeInTheDocument();
    expect(screen.getByText('Rendering raw data payload')).toBeInTheDocument();
    expect(screen.getByText(rawPattern)).toBeInTheDocument();
    expect(screen.queryByTestId('canvas-mini-app-empty')).not.toBeInTheDocument();
  });

});
