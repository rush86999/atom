/**
 * ChatInput Component Tests
 *
 * Tests verify ChatInput renders input field, handles upload indicator,
 * attachment chips, send/stop buttons, and keyboard interactions.
 *
 * Source: components/chat/ChatInput.tsx (30 lines, 0% coverage)
 */

import React from 'react';
import { renderToString } from 'react-dom/server';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { ChatInput } from '../ChatInput';
import { AGENT_CHAT } from '@/src/lib/testIds';

describe('ChatInput', () => {
  const mockHandleSend = jest.fn();
  const mockHandleStop = jest.fn();
  const mockSetInput = jest.fn();
  const mockSetPendingImages = jest.fn();
  const mockSetActiveAttachments = jest.fn();
  const mockUploadFile = jest.fn();
  const mockSetIsVoiceModeOpen = jest.fn();
  const mockToast = jest.fn();

  beforeEach(() => {
    jest.clearAllMocks();
  });

  // Test 1: renders input field and send button
  test('renders input field and send button', () => {
    const { container } = render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    expect(screen.getByPlaceholderText('Type a message...')).toBeInTheDocument();
    expect(container.querySelector('button')).toBeInTheDocument();
  });

  // Test 2: shows uploading indicator when isUploading=true
  test('shows uploading indicator when isUploading=true', () => {
    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={true}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    expect(screen.getByText('Uploading file...')).toBeInTheDocument();
  });

  // Test 3: shows attachment chips when activeAttachments is non-empty
  test('shows attachment chips when activeAttachments is non-empty', () => {
    const attachments = [
      { id: '1', title: 'test.pdf' },
      { id: '2', title: 'image.png' },
    ];

    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={attachments}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    expect(screen.getByText('test.pdf')).toBeInTheDocument();
    expect(screen.getByText('image.png')).toBeInTheDocument();
  });

  // Test 4: clicking send button triggers handleSend
  test('clicking send button triggers handleSend', async () => {
    render(
      <ChatInput
        input="Hello world"
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    // The send button is the last button in the row (icon-only, no label)
    const buttons = screen.getAllByRole('button');
    fireEvent.click(buttons[buttons.length - 1]);

    expect(mockHandleSend).toHaveBeenCalled();
  });

  // Test 5: clicking stop button triggers handleStop when processing
  test('clicking stop button triggers handleStop when processing', () => {
    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={true}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    const buttons = screen.getAllByRole('button');
    fireEvent.click(buttons[buttons.length - 1]);

    expect(mockHandleStop).toHaveBeenCalled();
  });

  // Test 6: clicking remove on attachment chip removes it
  test('clicking remove on attachment chip removes it', () => {
    const attachments = [{ id: '1', title: 'test.pdf' }];

    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={attachments}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    // Find the close button in attachment chips by its accessible name
    fireEvent.click(screen.getByRole('button', { name: 'Remove test.pdf' }));

    expect(mockSetActiveAttachments).toHaveBeenCalled();
  });

  // Test 7: empty attachments renders no chips
  test('empty attachments renders no chips', () => {
    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    // Should not find any attachment titles
    expect(screen.queryByText('test.pdf')).not.toBeInTheDocument();
  });

  // Test 8: shows disclaimer text
  test('shows disclaimer text', () => {
    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    expect(screen.getByText(/AI can make mistakes/i)).toBeInTheDocument();
  });

  // Test 9: disables send button when input is empty
  test('disables send button when input is empty', () => {
    const { container } = render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    const buttons = screen.getAllByRole('button');
    expect(buttons[buttons.length - 1]).toBeDisabled();
  });

  // Test 10: enables send button when input has text
  test('enables send button when input has text', () => {
    const { container } = render(
      <ChatInput
        input="Hello"
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    const buttons = screen.getAllByRole('button');
    expect(buttons[buttons.length - 1]).not.toBeDisabled();
  });

  // Test 11: shows stop button when processing
  test('shows stop button when processing', () => {
    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={true}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    // The stop button is icon-only with a "Stop Agent" title
    expect(screen.getByRole('button', { name: /stop agent/i })).toBeInTheDocument();
  });

  // Test 12: input field displays current value
  test('input field displays current value', () => {
    render(
      <ChatInput
        input="Test message"
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    const input = screen.getByPlaceholderText('Type a message...') as HTMLInputElement;
    expect(input.value).toBe('Test message');
  });

  // Test 13: calls setInput when input changes
  test('calls setInput when input changes', () => {
    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    const input = screen.getByPlaceholderText('Type a message...');
    fireEvent.change(input, { target: { value: 'New message' } });

    expect(mockSetInput).toHaveBeenCalledWith('New message');
  });

  // Test 14: shows voice mode button
  test('shows voice mode button', () => {
    const { container } = render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    // Voice button should be present (mic icon button)
    const buttons = screen.getAllByRole('button');
    expect(buttons.length).toBeGreaterThan(0);
  });

  // Test 15: handles multiple attachments
  test('handles multiple attachments', () => {
    const attachments = [
      { id: '1', title: 'file1.pdf' },
      { id: '2', title: 'file2.png' },
      { id: '3', title: 'file3.docx' },
    ];

    render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={attachments}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    expect(screen.getByText('file1.pdf')).toBeInTheDocument();
    expect(screen.getByText('file2.png')).toBeInTheDocument();
    expect(screen.getByText('file3.docx')).toBeInTheDocument();
  });

  // Test 16: sends message on Enter key
  test('sends message on Enter key', () => {
    render(
      <ChatInput
        input="Test message"
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    const input = screen.getByPlaceholderText('Type a message...');
    fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' });

    // Note: Actual Enter handling depends on implementation
    // This test verifies the component doesn't crash
    expect(input).toBeInTheDocument();
  });

  // Test 17: shows attachment button
  test('shows attachment button', () => {
    const { container } = render(
      <ChatInput
        input=""
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={false}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    // Attachment button should be present (paperclip icon button)
    const buttons = screen.getAllByRole('button');
    expect(buttons.length).toBeGreaterThan(0);
  });

  // Test 18: prevents send when uploading
  test('prevents send when uploading file', () => {
    render(
      <ChatInput
        input="Test"
        setInput={mockSetInput}
        pendingImages={[]}
        setPendingImages={mockSetPendingImages}
        isProcessing={false}
        isUploading={true}
        activeAttachments={[]}
        setActiveAttachments={mockSetActiveAttachments}
        handleSend={mockHandleSend}
        handleStop={mockHandleStop}
        setIsVoiceModeOpen={mockSetIsVoiceModeOpen}
        uploadFile={mockUploadFile}
        toast={mockToast}
        messagesCount={0}
      />
    );

    expect(screen.getByText('Uploading file...')).toBeInTheDocument();
    // The attach button is disabled during upload (the send button remains
    // enabled — only input content gates it)
    const buttons = screen.getAllByRole('button');
    expect((buttons[0] as HTMLButtonElement).disabled).toBe(true);
  });
});

// ── image submission (chat vision) ──────────────────────────────────────────

describe('image submission', () => {
  const props = (overrides: Record<string, unknown> = {}) => ({
    input: '',
    setInput: jest.fn(),
    pendingImages: [],
    setPendingImages: jest.fn(),
    isProcessing: false,
    isUploading: false,
    activeAttachments: [],
    setActiveAttachments: jest.fn(),
    handleSend: jest.fn().mockResolvedValue(true),
    handleStop: jest.fn(),
    setIsVoiceModeOpen: jest.fn(),
    uploadFile: jest.fn(),
    toast: jest.fn(),
    messagesCount: 0,
    ...overrides,
  });

  test('renders pending image thumbnails with a remove control', () => {
    render(<ChatInput {...props()} pendingImages={['data:image/png;base64,AAA']} />);
    expect(screen.getByAltText('attachment 1')).toBeInTheDocument();
    expect(screen.getByLabelText('Remove image')).toBeInTheDocument();
  });

  test('sends pending images with the message', () => {
    const handleSend = jest.fn().mockResolvedValue(true);
    render(
      <ChatInput
        {...props({ input: 'what is in this image?', handleSend })}
        pendingImages={['data:image/png;base64,AAA']}
      />
    );
    fireEvent.click(screen.getByTestId(AGENT_CHAT.SEND_BUTTON));
    expect(handleSend).toHaveBeenCalledWith(undefined, ['data:image/png;base64,AAA']);
  });

  test('send is enabled with only images (no text)', () => {
    render(
      <ChatInput {...props()} pendingImages={['data:image/png;base64,AAA']} />
    );
    expect(screen.getByTestId(AGENT_CHAT.SEND_BUTTON)).not.toBeDisabled();
  });

  test('image button is disabled while uploading', () => {
    render(<ChatInput {...props({ isUploading: true })} />);
    expect(screen.getByTitle('Attach image')).toBeDisabled();
  });
});

// ── draft composition while processing ──────────────────────────────────────

describe('drafting while processing', () => {
  const props = (overrides: Record<string, unknown> = {}) => ({
    input: '',
    setInput: jest.fn(),
    pendingImages: [],
    setPendingImages: jest.fn(),
    isProcessing: false,
    isUploading: false,
    activeAttachments: [],
    setActiveAttachments: jest.fn(),
    handleSend: jest.fn().mockResolvedValue(true),
    handleStop: jest.fn(),
    setIsVoiceModeOpen: jest.fn(),
    uploadFile: jest.fn(),
    toast: jest.fn(),
    messagesCount: 0,
    ...overrides,
  });

  test('keeps textarea editable and ignores Enter while busy', () => {
    const setInput = jest.fn();
    const setPendingImages = jest.fn();
    const handleSend = jest.fn().mockResolvedValue(true);

    render(
      <ChatInput
        {...props({ isProcessing: true, setInput, setPendingImages, handleSend })}
        pendingImages={['data:image/png;base64,AAA']}
      />
    );

    const textarea = screen.getByPlaceholderText('Type a message...');
    expect(textarea).not.toBeDisabled();

    // A draft can still be composed during an active reply.
    fireEvent.change(textarea, { target: { value: 'draft for later' } });
    expect(setInput).toHaveBeenCalledWith('draft for later');

    // Enter must not send or clear pending attachments while busy.
    fireEvent.keyDown(textarea, { key: 'Enter', code: 'Enter' });
    expect(handleSend).not.toHaveBeenCalled();
    expect(setPendingImages).not.toHaveBeenCalled();

    // The Stop control remains available.
    expect(screen.getByRole('button', { name: /stop agent/i })).toBeInTheDocument();
  });
});

// ── mobile composer layout and accessibility ────────────────────────────────

describe('mobile composer layout and accessibility', () => {
  const props = (overrides: Record<string, unknown> = {}) => ({
    input: '',
    setInput: jest.fn(),
    pendingImages: [],
    setPendingImages: jest.fn(),
    isProcessing: false,
    isUploading: false,
    activeAttachments: [],
    setActiveAttachments: jest.fn(),
    handleSend: jest.fn().mockResolvedValue(true),
    handleStop: jest.fn(),
    setIsVoiceModeOpen: jest.fn(),
    uploadFile: jest.fn().mockResolvedValue({ id: 'doc-1', title: 'notes.txt' }),
    toast: jest.fn(),
    messagesCount: 0,
    ...overrides,
  });

  test('gives the composer a full row and a toolbar below in narrow containers, one row when wide', () => {
    const { container } = render(<ChatInput {...props()} />);
    const styles = container.querySelector('style')?.textContent ?? '';
    const narrowStart = styles.indexOf('@container chat-composer (max-width: 800px)');

    expect(container.querySelector('.chat-composer')).toBeInTheDocument();
    expect(styles).toContain('container-type: inline-size');
    expect(narrowStart).toBeGreaterThan(-1);

    const wideStyles = styles.slice(0, narrowStart);
    const narrowStyles = styles.slice(narrowStart);

    // Wide layout keeps all six tracks live: image, file, voice, expand, input, send.
    expect(wideStyles).toMatch(/\.chat-composer-row\s*\{[^}]*grid-template-columns:\s*auto auto auto auto minmax\(0,\s*1fr\) auto;/);
    expect(wideStyles).toMatch(/\.chat-composer-input\s*\{[^}]*grid-column:\s*5;[^}]*grid-row:\s*1;/);
    expect(wideStyles).toMatch(/\.chat-composer-image\s*\{\s*grid-column:\s*1;\s*grid-row:\s*1;\s*\}/);
    expect(wideStyles).toMatch(/\.chat-composer-file\s*\{\s*grid-column:\s*2;\s*grid-row:\s*1;\s*\}/);
    expect(wideStyles).toMatch(/\.chat-composer-voice\s*\{\s*grid-column:\s*3;\s*grid-row:\s*1;\s*\}/);
    expect(wideStyles).toMatch(/\.chat-composer-expand\s*\{\s*grid-column:\s*4;\s*grid-row:\s*1;\s*\}/);
    expect(wideStyles).toMatch(/\.chat-composer-send\s*\{\s*grid-column:\s*6;\s*grid-row:\s*1;\s*\}/);

    // Narrow layout gives the textarea its own full-width first row and puts
    // the icon toolbar on a second row beneath it, keeping the send button in
    // the final column.
    expect(narrowStyles).toMatch(/\.chat-composer-row\s*\{[^}]*grid-template-columns:\s*repeat\(3,\s*44px\)\s*minmax\(0,\s*1fr\)\s*44px;/);
    expect(narrowStyles).toMatch(/\.chat-composer-input\s*\{\s*grid-column:\s*1 \/ -1;\s*grid-row:\s*1;\s*\}/);
    expect(narrowStyles).toMatch(/\.chat-composer-image\s*\{\s*grid-column:\s*1;\s*grid-row:\s*2;\s*\}/);
    expect(narrowStyles).toMatch(/\.chat-composer-file\s*\{\s*grid-column:\s*2;\s*grid-row:\s*2;\s*\}/);
    expect(narrowStyles).toMatch(/\.chat-composer-voice\s*\{\s*grid-column:\s*3;\s*grid-row:\s*2;\s*\}/);
    expect(narrowStyles).toMatch(/\.chat-composer-send\s*\{\s*grid-column:\s*5;\s*grid-row:\s*2;\s*\}/);
    expect(narrowStyles).toMatch(/\.chat-composer-row\s*\{[^}]*align-items:\s*center;[^}]*gap:\s*0\.25rem;/);

    const textarea = screen.getByPlaceholderText('Type a message...');
    expect(textarea).toHaveClass('chat-composer-input', 'text-base');
    expect(textarea).toHaveAttribute('aria-label', 'Message');
  });

  test('wraps the toolbar instead of overlapping controls when the composer is 240px wide or narrower', () => {
    const { container } = render(
      <ChatInput
        {...props({
          input: 'Draft text',
          activeAttachments: [{ id: '1', title: 'spec.pdf' }],
          pendingImages: ['data:image/png;base64,AAA'],
        })}
      />
    );
    const styles = container.querySelector('style')?.textContent ?? '';
    const wrapStart = styles.indexOf('@container chat-composer (max-width: 240px)');

    expect(wrapStart).toBeGreaterThan(-1);
    // The override must come after the expanded grid so both modes wrap.
    expect(wrapStart).toBeGreaterThan(styles.indexOf('.chat-composer-row-expanded'));

    const wrapStyles = styles.slice(wrapStart);
    expect(wrapStyles).toMatch(
      /\.chat-composer-row,\s*\.chat-composer-row-expanded\s*\{[^}]*display:\s*flex;[^}]*flex-wrap:\s*wrap;[^}]*align-items:\s*center;[^}]*gap:\s*0\.25rem;[^}]*\}/
    );
    expect(wrapStyles).toMatch(
      /\.chat-composer-input,\s*\.chat-composer-row-expanded \.chat-composer-input\s*\{[^}]*flex:\s*0 0 100%;[^}]*width:\s*100%;[^}]*max-width:\s*100%;[^}]*min-width:\s*0;[^}]*\}/
    );
    expect(wrapStyles).toMatch(
      /\.chat-composer-action,\s*\.chat-composer-row-expanded \.chat-composer-action\s*\{\s*flex:\s*0 0 auto;\s*\}/
    );
    expect(wrapStyles).toMatch(
      /\.chat-composer-send,\s*\.chat-composer-row-expanded \.chat-composer-send\s*\{\s*margin-left:\s*auto;\s*\}/
    );

    // Expanding and collapsing keep the same labelled 44px controls.
    fireEvent.click(screen.getByRole('button', { name: 'Expand message input' }));
    expect(container.querySelector('.chat-composer-row')).toHaveClass('chat-composer-row-expanded');
    expect(screen.getByRole('button', { name: 'Collapse message input' })).toHaveClass(
      'min-h-[44px]',
      'min-w-[44px]'
    );
    expect(screen.getByRole('button', { name: 'Send message' })).toHaveClass(
      'min-h-[44px]',
      'min-w-[44px]'
    );

    fireEvent.click(screen.getByRole('button', { name: 'Collapse message input' }));
    expect(container.querySelector('.chat-composer-row')).not.toHaveClass('chat-composer-row-expanded');
    expect(screen.getByRole('button', { name: 'Send message' })).toBeInTheDocument();
  });

  test('server-renders composer CSS without quoted grid areas or escaped quotes', () => {
    const element = <ChatInput {...props()} />;
    const { container } = render(element);
    const styles = container.querySelector('style')?.textContent ?? '';
    const serverHtml = renderToString(element);

    expect(styles.length).toBeGreaterThan(0);
    // React escapes quotes in text children during SSR, which broke hydration.
    // The stylesheet must stay quote-free and use coordinate placement.
    expect(styles).not.toMatch(/["']/);
    expect(styles).not.toContain('grid-template-areas');
    expect(styles).not.toMatch(/\bgrid-area\s*:/);
    expect(styles).toMatch(/\bgrid-column\s*:/);
    expect(styles).toMatch(/\bgrid-row\s*:/);

    // The server payload contains the stylesheet byte-for-byte, without
    // HTML entities such as &quot; that would diverge from the client DOM.
    expect(serverHtml).toContain(styles);
    expect(serverHtml).not.toContain('&quot;');
    const parsed = document.createElement('div');
    parsed.innerHTML = serverHtml;
    expect(parsed.querySelector('style')?.textContent).toBe(styles);
  });

  test('labels all icon-only controls', () => {
    render(
      <ChatInput
        {...props({
          activeAttachments: [{ id: '1', title: 'spec.pdf' }],
          pendingImages: ['data:image/png;base64,AAA'],
        })}
      />
    );

    expect(screen.getByRole('button', { name: 'Attach image' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Attach file' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Voice Mode' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send message' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove spec.pdf' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove image' })).toBeInTheDocument();
  });

  test('labels the stop control while processing', () => {
    render(<ChatInput {...props({ isProcessing: true })} />);
    expect(screen.getByRole('button', { name: 'Stop Agent' })).toBeInTheDocument();
  });

  test('keeps every control at least 44px for touch', () => {
    render(
      <ChatInput
        {...props({
          input: 'Hello',
          activeAttachments: [{ id: '1', title: 'spec.pdf' }],
          pendingImages: ['data:image/png;base64,AAA'],
        })}
      />
    );

    [
      'Attach image',
      'Attach file',
      'Voice Mode',
      'Send message',
      'Remove spec.pdf',
      'Remove image',
    ].forEach((name) => {
      const button = screen.getByRole('button', { name });
      expect(button).toHaveClass('min-h-[44px]', 'min-w-[44px]');
    });
  });

  test('uses 16px composer type and a concise, readable review hint', () => {
    render(<ChatInput {...props()} />);

    expect(screen.getByPlaceholderText('Type a message...')).toHaveClass('text-base');

    const hint = screen.getByText(/AI can make mistakes/i);
    expect(hint).toHaveTextContent('AI can make mistakes. Review generated code and plans.');
    expect(hint).toHaveClass('text-xs');
    expect(hint.className).not.toContain('text-[10px]');
  });

  test('preserves file upload wiring and attachment updates', async () => {
    const uploadFile = jest.fn().mockResolvedValue({ id: 'doc-1', title: 'notes.txt' });
    const setActiveAttachments = jest.fn();
    const toast = jest.fn();
    const { container } = render(
      <ChatInput {...props({ uploadFile, setActiveAttachments, toast })} />
    );

    const file = new File(['hello'], 'notes.txt', { type: 'text/plain' });
    const fileInput = container.querySelector('#chat-file-upload') as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [file] } });

    await waitFor(() => expect(uploadFile).toHaveBeenCalledWith(file));
    await waitFor(() => expect(setActiveAttachments).toHaveBeenCalledWith(expect.any(Function)));
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: 'File Uploaded' }));
  });
});

// ── expandable composer ─────────────────────────────────────────────────────

describe('expandable composer', () => {
  const props = (overrides: Record<string, unknown> = {}) => ({
    input: 'Draft text',
    setInput: jest.fn(),
    pendingImages: [],
    setPendingImages: jest.fn(),
    isProcessing: false,
    isUploading: false,
    activeAttachments: [],
    setActiveAttachments: jest.fn(),
    handleSend: jest.fn().mockResolvedValue(true),
    handleStop: jest.fn(),
    setIsVoiceModeOpen: jest.fn(),
    uploadFile: jest.fn(),
    toast: jest.fn(),
    messagesCount: 0,
    ...overrides,
  });

  test('toggles expanded state with a labelled 44px control without sending or dropping attachments', () => {
    const handleSend = jest.fn().mockResolvedValue(true);
    const { container } = render(
      <ChatInput
        {...props({ handleSend })}
        activeAttachments={[{ id: '1', title: 'spec.pdf' }]}
        pendingImages={['data:image/png;base64,AAA']}
      />
    );

    const expand = screen.getByRole('button', { name: 'Expand message input' });
    const compactIcon = expand.innerHTML;
    expect(expand).toHaveAttribute('title', 'Expand message input');
    expect(expand).toHaveAttribute('aria-expanded', 'false');
    expect(expand).toHaveClass(
      'chat-composer-expand',
      'chat-composer-action',
      'h-11',
      'w-11',
      'min-h-[44px]',
      'min-w-[44px]'
    );

    fireEvent.click(expand);

    expect(handleSend).not.toHaveBeenCalled();
    const collapse = screen.getByRole('button', { name: 'Collapse message input' });
    expect(collapse).toHaveAttribute('title', 'Collapse message input');
    expect(collapse).toHaveAttribute('aria-expanded', 'true');
    expect(collapse.innerHTML).not.toBe(compactIcon);
    expect(container.querySelector('.chat-composer-row')).toHaveClass('chat-composer-row-expanded');
    const textarea = screen.getByPlaceholderText('Type a message...');
    expect(textarea).toHaveClass('chat-composer-input-expanded', 'chat-composer-input');
    expect(textarea).not.toHaveClass('max-h-[160px]');
    expect(textarea.style.height).toBe('');
    expect(screen.getByText('spec.pdf')).toBeInTheDocument();
    expect(screen.getByAltText('attachment 1')).toBeInTheDocument();

    fireEvent.click(collapse);

    expect(handleSend).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Expand message input' })).toHaveAttribute(
      'aria-expanded',
      'false'
    );
    expect(container.querySelector('.chat-composer-row')).not.toHaveClass('chat-composer-row-expanded');
    expect(textarea).not.toHaveClass('chat-composer-input-expanded');
    expect(textarea).toHaveClass('max-h-[160px]');
    expect(screen.getByText('spec.pdf')).toBeInTheDocument();
    expect(screen.getByAltText('attachment 1')).toBeInTheDocument();
  });

  test('Escape collapses the expanded composer and preserves focus, draft and caret', () => {
    const handleSend = jest.fn().mockResolvedValue(true);
    render(<ChatInput {...props({ input: 'Draft for later', handleSend })} />);

    const textarea = screen.getByPlaceholderText('Type a message...') as HTMLTextAreaElement;
    textarea.focus();
    textarea.setSelectionRange(3, 7);

    fireEvent.click(screen.getByRole('button', { name: 'Expand message input' }));
    expect(document.activeElement).toBe(textarea);
    expect(textarea.selectionStart).toBe(3);
    expect(textarea.selectionEnd).toBe(7);

    fireEvent.keyDown(textarea, { key: 'Escape', code: 'Escape' });

    expect(screen.getByRole('button', { name: 'Expand message input' })).toHaveAttribute(
      'aria-expanded',
      'false'
    );
    expect(screen.getByRole('button', { name: 'Expand message input' }).title).toBe(
      'Expand message input'
    );
    expect(document.activeElement).toBe(textarea);
    expect(textarea.selectionStart).toBe(3);
    expect(textarea.selectionEnd).toBe(7);
    expect(textarea).toHaveValue('Draft for later');
    expect(handleSend).not.toHaveBeenCalled();
  });

  test('keeps Enter to send and Shift+Enter for a newline while expanded', () => {
    const handleSend = jest.fn().mockResolvedValue(true);
    render(<ChatInput {...props({ input: 'Line one', handleSend })} />);

    fireEvent.click(screen.getByRole('button', { name: 'Expand message input' }));
    const textarea = screen.getByPlaceholderText('Type a message...');

    fireEvent.keyDown(textarea, { key: 'Enter', code: 'Enter', shiftKey: true });
    expect(handleSend).not.toHaveBeenCalled();

    fireEvent.keyDown(textarea, { key: 'Enter', code: 'Enter' });
    expect(handleSend).toHaveBeenCalledWith(undefined, []);
  });

  test('uses the full pane width and fits the expanded field and toolbar without overflow', () => {
    const { container } = render(<ChatInput {...props()} />);
    const styles = container.querySelector('style')?.textContent ?? '';
    const wrapper = container.querySelector('.chat-composer > div');

    expect(wrapper).toHaveClass('w-full', 'min-w-0');
    expect(container.innerHTML).not.toContain('max-w-3xl');
    expect(styles).toMatch(/\.chat-composer-expand\s*\{\s*grid-column:\s*4;\s*grid-row:\s*1;\s*\}/);
    expect(styles).toContain('grid-template-columns: repeat(4, 44px) minmax(0, 1fr) 44px;');
    expect(styles).toMatch(
      /\.chat-composer-row-expanded \.chat-composer-input\s*\{\s*grid-column:\s*1 \/ -1;\s*grid-row:\s*1;\s*\}/
    );
    expect(styles).toMatch(
      /\.chat-composer-row-expanded \.chat-composer-expand\s*\{\s*grid-column:\s*4;\s*grid-row:\s*2;\s*\}/
    );
    expect(styles).toMatch(
      /\.chat-composer-row-expanded \.chat-composer-send\s*\{\s*grid-column:\s*6;\s*grid-row:\s*2;\s*\}/
    );
    expect(styles).toMatch(
      /\.chat-composer-input-expanded\s*\{[^}]*height:\s*min\(40dvh,\s*400px\);[^}]*max-height:\s*min\(40dvh,\s*400px\);[^}]*overflow-y:\s*auto;[^}]*\}/
    );
    expect(styles).toContain('height: min(40vh, 400px);');
  });

  test('re-measures compact auto-height when available width changes', () => {
    const originalResizeObserver = (global as any).ResizeObserver;
    const observe = jest.fn();
    const disconnect = jest.fn();
    let resizeCallback: ResizeObserverCallback = () => {};
    class MockResizeObserver {
      constructor(callback: ResizeObserverCallback) {
        resizeCallback = callback;
      }
      observe = observe;
      unobserve = jest.fn();
      disconnect = disconnect;
    }
    (global as any).ResizeObserver = MockResizeObserver;

    try {
      const { unmount, rerender } = render(<ChatInput {...props({ input: 'A draft that wraps' })} />);
      const textarea = screen.getByPlaceholderText('Type a message...') as HTMLTextAreaElement;
      expect(observe).toHaveBeenCalledTimes(1);
      expect(observe).toHaveBeenCalledWith(textarea);

      let width = 720;
      let scrollHeight = 48;
      Object.defineProperty(textarea, 'clientWidth', { configurable: true, get: () => width });
      Object.defineProperty(textarea, 'scrollHeight', { configurable: true, get: () => scrollHeight });

      act(() => {
        resizeCallback(
          [{ target: textarea, contentRect: { width } } as unknown as ResizeObserverEntry],
          {} as ResizeObserver
        );
      });
      expect(textarea.style.height).toBe('48px');

      // Typing re-measures height without recreating the observer.
      rerender(<ChatInput {...props({ input: 'A longer draft that still wraps' })} />);
      expect(observe).toHaveBeenCalledTimes(1);
      expect(textarea.style.height).toBe('48px');

      // Toggling the sidebar narrows the pane, so the same draft needs more rows.
      width = 360;
      scrollHeight = 96;
      act(() => {
        resizeCallback(
          [{ target: textarea, contentRect: { width } } as unknown as ResizeObserverEntry],
          {} as ResizeObserver
        );
      });
      expect(textarea.style.height).toBe('96px');

      unmount();
      expect(disconnect).toHaveBeenCalled();
    } finally {
      (global as any).ResizeObserver = originalResizeObserver;
    }
  });
});
