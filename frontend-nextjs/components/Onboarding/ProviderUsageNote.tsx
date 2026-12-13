import React from "react";
import { providerUsageNote } from "@/lib/provider-checks";

interface ProviderUsageNoteProps {
  providerId: string;
}

export function ProviderUsageNote({ providerId }: ProviderUsageNoteProps) {
  const note = providerUsageNote(providerId);

  if (!note) {
    return null;
  }

  return <p className="mt-2 text-xs text-muted-foreground">{note}</p>;
}
