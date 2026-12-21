import React, { useEffect, useId, useRef, useState } from 'react';
import EventSourcePicker, { type EventBinding } from './EventSourcePicker';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';

export interface EventRequestBinding extends EventBinding {
  textField: string;
}

export interface EventEnablePanelProps {
  expectedEventType: string;
  currentBinding?: EventRequestBinding;
  onRequest: (binding: EventRequestBinding) => void | Promise<void>;
}

const EMPTY: EventRequestBinding = {
  connection_id: '',
  source: '',
  event_type: '',
  enabled: false,
  textField: '',
};

function toDraft(binding?: EventRequestBinding): EventRequestBinding {
  return binding
    ? {
        connection_id: binding.connection_id,
        source: binding.source,
        event_type: binding.event_type,
        enabled: binding.enabled,
        textField: binding.textField,
      }
    : EMPTY;
}

function bindingKey(binding?: EventRequestBinding): string {
  return binding
    ? JSON.stringify([
        binding.connection_id,
        binding.source,
        binding.event_type,
        binding.enabled,
        binding.textField,
      ])
    : '';
}

function validate(draft: EventRequestBinding, expectedEventType: string): string {
  if (!draft.connection_id || !draft.source) return 'Select an event source.';
  if (!draft.event_type) return 'Select an event.';
  if (draft.event_type !== expectedEventType) {
    return `Select the exact "${expectedEventType}" event for this integration.`;
  }
  if (!/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(draft.textField.trim())) return 'Enter one text field name.';
  return '';
}

export default function EventEnablePanel({
  expectedEventType,
  currentBinding,
  onRequest,
}: EventEnablePanelProps) {
  const [draft, setDraft] = useState<EventRequestBinding>(() => toDraft(currentBinding));
  const [confirmed, setConfirmed] = useState<EventRequestBinding | undefined>(() =>
    currentBinding?.enabled ? { ...currentBinding } : undefined,
  );
  const [pending, setPending] = useState<'enable' | 'disable' | null>(null);
  const [error, setError] = useState('');
  const busyRef = useRef(false);
  const aliveRef = useRef(true);
  const propKey = bindingKey(currentBinding);
  const lastPropKey = useRef(propKey);
  const headingId = useId();
  const fieldId = useId();
  const hintId = useId();
  const errorId = useId();

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (propKey === lastPropKey.current) return;
    lastPropKey.current = propKey;
    if (currentBinding) setDraft(toDraft(currentBinding));
    setConfirmed(currentBinding?.enabled ? { ...currentBinding } : undefined);
    setError('');
  }, [propKey, currentBinding]);

  async function send(action: 'enable' | 'disable', payload: EventRequestBinding) {
    if (busyRef.current) return;
    busyRef.current = true;
    setPending(action);
    setError('');
    try {
      await onRequest(payload);
      if (!aliveRef.current) return;
      setConfirmed(action === 'enable' ? payload : undefined);
    } catch (reason) {
      if (aliveRef.current) {
        setError(reason instanceof Error ? reason.message : 'Event setup could not be confirmed.');
      }
    } finally {
      busyRef.current = false;
      if (aliveRef.current) setPending(null);
    }
  }

  function handlePickerChange(next: EventBinding) {
    setError('');
    setDraft(previous => ({
      connection_id: next.connection_id,
      source: next.source,
      event_type: next.event_type,
      enabled: next.enabled,
      textField: previous.textField,
    }));
  }

  function handleEnable() {
    if (busyRef.current) return;
    const problem = validate(draft, expectedEventType);
    if (problem) {
      setError(problem);
      return;
    }
    void send('enable', {
      connection_id: draft.connection_id,
      source: draft.source,
      event_type: draft.event_type,
      enabled: true,
      textField: draft.textField.trim(),
    });
  }

  function handleDisable() {
    if (busyRef.current || !confirmed?.enabled) return;
    void send('disable', { ...confirmed, enabled: false });
  }

  const active = confirmed?.enabled ? confirmed : undefined;
  const pickerBinding: EventBinding = {
    connection_id: draft.connection_id,
    source: draft.source,
    event_type: draft.event_type,
    enabled: draft.enabled,
  };
  const status =
    pending === 'enable'
      ? 'Sending enable request…'
      : pending === 'disable'
        ? 'Sending disable request…'
        : '';

  return (
    <section className="mt-4 space-y-3 border-t pt-4" aria-labelledby={headingId} aria-busy={pending !== null}>
      <h3 id={headingId} className="text-sm font-medium">Event source</h3>
      <p className="text-xs text-muted-foreground">Select the {expectedEventType} event for this workflow.</p>

      <EventSourcePicker binding={pickerBinding} onChange={handlePickerChange} />

      <div className="space-y-2">
        <Label htmlFor={fieldId}>Text field to classify</Label>
        <Input
          id={fieldId}
          type="text"
          value={draft.textField}
          disabled={pending !== null}
          autoComplete="off"
          spellCheck={false}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${hintId} ${errorId}` : hintId}
          onChange={event => {
            setError('');
            setDraft(previous => ({ ...previous, textField: event.target.value }));
          }}
        />
        <p id={hintId} className="text-xs text-muted-foreground">
          Use a field name from the event, such as subject.
        </p>
      </div>

      <Button type="button" onClick={handleEnable} disabled={pending !== null}>
        Enable event
      </Button>

      {active && (
        <>
          <p>
            Active for {active.event_type} from {active.source}. Classifies {active.textField}.
          </p>
          <Button type="button" variant="outline" onClick={handleDisable} disabled={pending !== null}>
            Disable event
          </Button>
        </>
      )}

      {status && (
        <p role="status" aria-live="polite">
          {status}
        </p>
      )}
      {error && (
        <p id={errorId} role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
