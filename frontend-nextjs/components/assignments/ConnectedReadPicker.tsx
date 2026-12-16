"use client";

import React, { useCallback, useId, useState } from "react";

import { apiClient } from "@/lib/api-client";

type ParameterProperty = {
  type?: string;
  title?: string;
  items?: { type?: string } | Array<{ type?: string }>;
};

type ParametersSchema = {
  type?: string;
  properties?: Record<string, ParameterProperty>;
  required?: string[];
};

type ConnectedReadAction = {
  action: string;
  description?: string;
  parameters_schema?: ParametersSchema;
};

type ConnectedReadsResponse = {
  actions?: ConnectedReadAction[];
};

type LoadStatus = "idle" | "loading" | "ready" | "error";

export type ConnectedReadPickerProps = {
  value: string;
  onChange: (name: string) => void;
  disabled?: boolean;
};

function friendlyTitle(action: string): string {
  const withoutPrefix = action.startsWith("connected.")
    ? action.slice("connected.".length)
    : action;
  const parts = withoutPrefix.split(".").filter(Boolean);
  const leaf = parts.pop() ?? withoutPrefix;
  const title = leaf
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/^\w/, (character) => character.toUpperCase());
  const namespace = parts
    .join(" ")
    .replace(/\b\w/g, (character) => character.toUpperCase());

  return namespace ? `${namespace} · ${title}` : title;
}

function unwrapResponse(response: unknown): ConnectedReadsResponse | undefined {
  if (!response || typeof response !== "object") return undefined;
  if ("data" in response) {
    return (response as { data?: ConnectedReadsResponse }).data;
  }
  return response as ConnectedReadsResponse;
}

async function fetchConnectedReads(): Promise<ConnectedReadAction[]> {
  const response = await apiClient.get<ConnectedReadsResponse>(
    "/api/assignments/connected-reads",
  );
  const payload = unwrapResponse(response);
  return Array.isArray(payload?.actions) ? payload.actions : [];
}

function fieldWords(name: string): string[] {
  return name
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/IDs\b/g, " \uE000")
    .replace(/([A-Z])([A-Z][a-z])/g, "$1 $2")
    .replace(/\uE000/g, "IDs")
    .replace(/[_-]+/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

function humanizeFieldName(name: string): string {
  const words = fieldWords(name);
  if (words.length === 0) return name;
  return words
    .map((word) => {
      const lower = word.toLowerCase();
      if (lower === "id") return "ID";
      if (lower === "ids") return "IDs";
      return lower.charAt(0).toUpperCase() + lower.slice(1);
    })
    .join(" ");
}

function isIdField(name: string): boolean {
  return fieldWords(name).some((word) => {
    const lower = word.toLowerCase();
    return lower === "id" || lower === "ids";
  });
}

function requiredHints(action: ConnectedReadAction | undefined) {
  const schema = action?.parameters_schema;
  const required = Array.isArray(schema?.required) ? schema.required : [];
  const seen = new Set<string>();
  return required
    .filter((name): name is string => typeof name === "string")
    .filter((name) => {
      if (seen.has(name)) return false;
      seen.add(name);
      return true;
    })
    .map((name) => {
      const property = schema?.properties?.[name];
      const title =
        typeof property?.title === "string" ? property.title.trim() : "";
      const label = title || humanizeFieldName(name);
      return {
        name,
        label,
        list: property?.type === "array",
        id: isIdField(name) || isIdField(label),
      };
    });
}

export function ConnectedReadPicker({
  value,
  onChange,
  disabled = false,
}: ConnectedReadPickerProps) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<LoadStatus>("idle");
  const [actions, setActions] = useState<ConnectedReadAction[]>([]);
  const selectId = useId();
  const panelId = useId();
  const descriptionId = useId();
  const hintsId = useId();

  const load = useCallback(async () => {
    if (disabled) return;

    setStatus("loading");
    try {
      const nextActions = await fetchConnectedReads();
      setActions(nextActions);
      setStatus("ready");
    } catch {
      setStatus("error");
    }
  }, [disabled]);

  const openPicker = useCallback(() => {
    setOpen(true);
    if (status === "idle" || status === "error") {
      void load();
    }
  }, [load, status]);

  const selected = actions.find((action) => action.action === value);
  const selectedTitle = value
    ? selected
      ? friendlyTitle(selected.action)
      : friendlyTitle(value)
    : "";
  const hints = requiredHints(selected);

  return (
    <div className="flex flex-col gap-2 text-[10px]">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={openPicker}
          disabled={disabled || status === "loading"}
          aria-expanded={open}
          aria-controls={panelId}
          className="rounded border border-slate-300 px-2 py-1 font-medium hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
        >
          Add a connected read
        </button>
        {value ? (
          <>
            <span
              className="max-w-[14rem] truncate text-slate-700"
              title={selected?.action ?? value}
            >
              {selectedTitle}
            </span>
            <button
              type="button"
              onClick={() => onChange("")}
              disabled={disabled}
              className="rounded px-1 py-1 text-slate-600 underline-offset-2 hover:underline disabled:cursor-not-allowed disabled:opacity-50"
            >
              Clear
            </button>
          </>
        ) : (
          <span className="text-slate-500">Optional</span>
        )}
      </div>

      {open ? (
        <div
          id={panelId}
          className="flex flex-col gap-2 rounded border border-slate-200 bg-white p-2"
        >
          {status === "loading" ? (
            <p role="status" className="text-slate-600">
              Loading connected reads…
            </p>
          ) : null}

          {status === "error" ? (
            <div role="alert" className="flex items-center gap-2 text-red-700">
              <span>Could not load connected reads.</span>
              <button
                type="button"
                onClick={() => void load()}
                disabled={disabled}
                className="rounded border border-red-300 px-2 py-1 font-medium hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Retry
              </button>
            </div>
          ) : null}

          {status === "ready" ? (
            <div className="flex flex-col gap-2">
              <label htmlFor={selectId} className="font-medium text-slate-700">
                Connected read
              </label>
              <select
                id={selectId}
                value={value}
                onChange={(event) => onChange(event.target.value)}
                disabled={disabled}
                aria-describedby={
                  selected ? `${descriptionId} ${hintsId}` : undefined
                }
                className="rounded border border-slate-300 bg-white px-2 py-1 text-[10px] disabled:cursor-not-allowed disabled:opacity-50"
              >
                <option value="">Choose a connected read…</option>
                {value && !selected ? (
                  <option value={value}>{friendlyTitle(value)} (current)</option>
                ) : null}
                {actions.map((action) => (
                  <option key={action.action} value={action.action}>
                    {friendlyTitle(action.action)}
                  </option>
                ))}
              </select>

              {selected ? (
                <div className="flex flex-col gap-1 text-slate-600">
                  <p id={descriptionId}>
                    {selected.description || "No description provided."}
                  </p>
                  {hints.length > 0 ? (
                    <div id={hintsId} className="flex flex-col gap-1">
                      <p>
                        Required fields include{" "}
                        {hints.map((hint, index) => (
                          <span key={hint.name}>
                            {index > 0 ? ", " : ""}
                            <span>{hint.label}</span>
                            {hint.list ? " (one or more)" : ""}
                          </span>
                        ))}
                        .
                      </p>
                      {hints.some((hint) => hint.id) ? (
                        <p>Use exact internal IDs where IDs are required.</p>
                      ) : null}
                      <details>
                        <summary className="cursor-pointer">Field names</summary>
                        <p>
                          {hints.map((hint, index) => (
                            <span key={hint.name}>
                              {index > 0 ? ", " : ""}
                              <code>{hint.name}</code>
                            </span>
                          ))}
                        </p>
                      </details>
                    </div>
                  ) : (
                    <p id={hintsId}>
                      Include the required fields from the selected action in
                      the objective.
                    </p>
                  )}
                </div>
              ) : (
                <p className="text-slate-500">
                  Choose one read to include. Nothing is selected automatically.
                </p>
              )}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
