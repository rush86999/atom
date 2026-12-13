import React, { useState, useEffect, useRef } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useToast } from "@/components/ui/use-toast";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Info, Loader2 } from "lucide-react";
import { businessFactsAPI } from "@/lib/api-admin";
import type { BusinessFact, CreateBusinessFactRequest, UpdateBusinessFactRequest } from "@/types/jit-verification";

interface BusinessFactFormProps {
  fact?: BusinessFact | null;
  onSubmit: () => void;
  onCancel: () => void;
}

type LatestConflictState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "error"; message: string }
  | {
      status: "ready";
      latest: BusinessFact;
      acknowledged: boolean;
      blockReason: string | null;
    };

/**
 * Business Fact Form
 *
 * Provides create/edit form for business facts.
 */
export const BusinessFactForm: React.FC<BusinessFactFormProps> = ({
  fact,
  onSubmit,
  onCancel,
}) => {
  const [formData, setFormData] = useState({
    fact: fact?.fact || "",
    citations: fact?.citations.join("\n") || "",
    reason: fact?.reason || "",
    domain: fact?.domain || "",
    verification_status: fact?.verification_status || "unverified",
  });
  const [submitting, setSubmitting] = useState(false);
  const [baseRevision, setBaseRevision] = useState<string | undefined>(fact?.revision);
  const [conflict, setConflict] = useState<LatestConflictState>({ status: "idle" });
  const factChangeTokenRef = useRef(0);
  const { toast } = useToast();

  const isEdit = !!fact;

  // Reset form when fact prop changes. The token also prevents an in-flight
  // conflict fetch from applying its response to a different fact.
  useEffect(() => {
    factChangeTokenRef.current += 1;
    setConflict({ status: "idle" });
    setBaseRevision(fact?.revision);
    setSubmitting(false);

    if (fact) {
      setFormData({
        fact: fact.fact,
        citations: fact.citations.join("\n"),
        reason: fact.reason,
        domain: fact.domain,
        verification_status: fact.verification_status,
      });
    }
  }, [fact]);

  const loadLatestFact = async () => {
    if (!isEdit || !fact) {
      return;
    }

    const requestToken = factChangeTokenRef.current;
    const factId = fact.id;

    setConflict({ status: "loading" });

    try {
      const response = await businessFactsAPI.getFact(factId);

      // Ignore a response that arrives after the component switched facts.
      if (requestToken !== factChangeTokenRef.current) {
        return;
      }

      const latest = response?.data;

      if (!latest || latest.id !== factId) {
        setConflict({
          status: "error",
          message: "The latest saved version does not match this fact. Reload to try again.",
        });
        return;
      }

      let blockReason: string | null = null;

      if (latest.verification_status === "deleted") {
        blockReason = "This fact has been deleted and can no longer be saved.";
      } else if (!latest.revision) {
        blockReason = "The latest saved version is missing a revision and cannot be used as a base.";
      }

      setConflict({
        status: "ready",
        latest,
        acknowledged: false,
        blockReason,
      });
    } catch (error: any) {
      if (requestToken !== factChangeTokenRef.current) {
        return;
      }

      setConflict({
        status: "error",
        message: error?.userMessage || "Unable to load the latest saved version.",
      });
    }
  };

  const acknowledgeLatestRevision = () => {
    if (conflict.status !== "ready" || conflict.blockReason || !conflict.latest.revision) {
      return;
    }

    setBaseRevision(conflict.latest.revision);
    setConflict({ ...conflict, acknowledged: true });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();

    // Validate
    if (!formData.fact.trim()) {
      toast({
        title: "Validation error",
        description: "Fact text is required",
        variant: "destructive",
      });
      return;
    }

    if (!formData.domain.trim()) {
      toast({
        title: "Validation error",
        description: "Domain is required",
        variant: "destructive",
      });
      return;
    }

    // Parse citations
    const citations = formData.citations
      .split("\n")
      .map((c) => c.trim())
      .filter((c) => c.length > 0);

    if (citations.length === 0) {
      toast({
        title: "Validation error",
        description: "At least one citation is required",
        variant: "destructive",
      });
      return;
    }

    let expectedRevision = baseRevision;

    if (isEdit && fact) {
      if (fact.verification_status === "deleted") {
        toast({
          title: "Cannot save fact",
          description: "This fact has been deleted and can no longer be saved.",
          variant: "destructive",
        });
        return;
      }

      if (conflict.status === "loading") {
        toast({
          title: "Conflict not resolved",
          description: "Wait for the latest saved version to load before saving.",
          variant: "destructive",
        });
        return;
      }

      if (conflict.status === "error") {
        toast({
          title: "Conflict not resolved",
          description: "Load the latest saved version before saving again.",
          variant: "destructive",
        });
        return;
      }

      if (conflict.status === "ready") {
        if (
          conflict.blockReason ||
          conflict.latest.id !== fact.id ||
          conflict.latest.verification_status === "deleted" ||
          !conflict.latest.revision
        ) {
          toast({
            title: "Cannot save fact",
            description:
              conflict.blockReason ||
              "The latest saved version cannot be used as a base for this draft.",
            variant: "destructive",
          });
          return;
        }

        if (!conflict.acknowledged) {
          toast({
            title: "Conflict not resolved",
            description:
              "Review the latest saved version and use its revision as the base before saving again.",
            variant: "destructive",
          });
          return;
        }

        expectedRevision = conflict.latest.revision;
      }
    }

    const requestToken = factChangeTokenRef.current;
    setSubmitting(true);

    try {
      if (isEdit && fact) {
        // Update existing fact
        const updateData: UpdateBusinessFactRequest = {
          fact: formData.fact,
          citations,
          reason: formData.reason,
          domain: formData.domain,
          verification_status: formData.verification_status as any,
          ...(expectedRevision ? { expected_revision: expectedRevision } : {}),
        };

        await businessFactsAPI.updateFact(fact.id, updateData);

        if (requestToken !== factChangeTokenRef.current) {
          return;
        }

        toast({
          title: "Fact updated",
          description: "Business fact has been updated successfully",
        });
      } else {
        // Create new fact
        const createData: CreateBusinessFactRequest = {
          fact: formData.fact,
          citations,
          reason: formData.reason,
          domain: formData.domain,
        };

        await businessFactsAPI.createFact(createData);

        if (requestToken !== factChangeTokenRef.current) {
          return;
        }

        toast({
          title: "Fact created",
          description: "New business fact has been created successfully",
        });
      }

      onSubmit();
    } catch (error: any) {
      if (requestToken !== factChangeTokenRef.current) {
        return;
      }

      if (isEdit && fact && error?.response?.status === 409) {
        await loadLatestFact();
        return;
      }

      console.error("Failed to save fact:", error);
      toast({
        title: isEdit ? "Update failed" : "Creation failed",
        description: error.userMessage || `Failed to ${isEdit ? "update" : "create"} business fact`,
        variant: "destructive",
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleChange = (
    field: keyof typeof formData,
    value: string
  ) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
  };

  const conflictBlocksSubmit =
    isEdit &&
    conflict.status !== "idle" &&
    (conflict.status !== "ready" ||
      !conflict.acknowledged ||
      !!conflict.blockReason);

  return (
    <Dialog open={true} onOpenChange={onCancel}>
      <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {isEdit ? "Edit Business Fact" : "Create Business Fact"}
          </DialogTitle>
          <DialogDescription>
            {isEdit
              ? "Update the business fact details and citations"
              : "Add a new business fact with citation verification"}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Fact Text */}
          <div className="space-y-2">
            <Label htmlFor="fact">Fact *</Label>
            <Textarea
              id="fact"
              placeholder="Invoices over $500 require VP approval"
              value={formData.fact}
              onChange={(e) => handleChange("fact", e.target.value)}
              rows={3}
              required
            />
          </div>

          {/* Domain */}
          <div className="space-y-2">
            <Label htmlFor="domain">Domain *</Label>
            <Input
              id="domain"
              placeholder="finance"
              value={formData.domain}
              onChange={(e) => handleChange("domain", e.target.value)}
              required
            />
            <p className="text-xs text-muted-foreground">
              The business domain this fact belongs to (e.g., finance, hr, operations)
            </p>
          </div>

          {/* Citations */}
          <div className="space-y-2">
            <Label htmlFor="citations">Citations *</Label>
            <Textarea
              id="citations"
              placeholder={`https://atom-citations-prod.bucket.s3.amazonaws.com/policy.pdf?page=4\nhttps://atom-citations-prod.bucket.s3.amazonaws.com/handbook.pdf#page=12`}
              value={formData.citations}
              onChange={(e) => handleChange("citations", e.target.value)}
              rows={6}
              className="font-mono text-sm"
              required
            />
            <p className="text-xs text-muted-foreground">
              One citation URL per line. These will be verified against R2/S3 storage.
            </p>
          </div>

          {/* Reason */}
          <div className="space-y-2">
            <Label htmlFor="reason">Reason</Label>
            <Textarea
              id="reason"
              placeholder="This policy ensures proper oversight of large expenditures"
              value={formData.reason}
              onChange={(e) => handleChange("reason", e.target.value)}
              rows={2}
            />
            <p className="text-xs text-muted-foreground">
              Explain why this fact exists or provide additional context
            </p>
          </div>

          {/* Verification Status (edit only) */}
          {isEdit && (
            <div className="space-y-2">
              <Label htmlFor="status">Verification Status</Label>
              <Select
                value={formData.verification_status}
                onValueChange={(value) => handleChange("verification_status", value)}
              >
                <SelectTrigger id="status">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="verified">Verified</SelectItem>
                  <SelectItem value="unverified">Unverified</SelectItem>
                  <SelectItem value="outdated">Outdated</SelectItem>
                </SelectContent>
              </Select>
            </div>
          )}

          {/* Latest saved version conflict */}
          {conflict.status !== "idle" && (
            <Alert
              variant={
                conflict.status === "error" ||
                (conflict.status === "ready" && conflict.blockReason)
                  ? "destructive"
                  : "default"
              }
              className={
                conflict.status === "error" ||
                (conflict.status === "ready" && conflict.blockReason)
                  ? undefined
                  : "border-amber-500/50 bg-amber-500/5"
              }
              role="alert"
              aria-label="Revision conflict"
              aria-live="polite"
            >
              {conflict.status === "loading" && (
                <AlertDescription className="flex items-center gap-2 text-sm">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Loading the latest saved version...
                </AlertDescription>
              )}

              {conflict.status === "error" && (
                <AlertDescription className="space-y-2 text-sm">
                  <p>
                    Could not load the latest saved version. Your draft has been kept.{" "}
                    {conflict.message}
                  </p>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={loadLatestFact}
                    disabled={submitting}
                  >
                    Retry loading latest
                  </Button>
                </AlertDescription>
              )}

              {conflict.status === "ready" && (
                <AlertDescription className="space-y-3 text-sm">
                  <p className="font-medium">
                    This fact changed since you started editing. Your draft has been
                    kept. Compare your draft with the saved version below.
                  </p>

                  <div className="space-y-2 text-sm">
                    <div className="grid grid-cols-2 gap-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      <span>Your draft</span>
                      <span>Saved</span>
                    </div>
                    <dl aria-label="Draft and saved business fact comparison" className="grid grid-cols-2 gap-x-3 gap-y-2">
                      {[
                        ["Fact", formData.fact, conflict.latest.fact],
                        ["Reason", formData.reason, conflict.latest.reason],
                        ["Domain", formData.domain, conflict.latest.domain],
                        ["Verification status", formData.verification_status, conflict.latest.verification_status],
                        ["Citations", String(formData.citations ?? "").trim(), (conflict.latest.citations ?? []).join("\n")],
                      ].map(([label, draft, saved]) => {
                        const changed = draft !== saved;
                        const value = `min-w-0 whitespace-pre-wrap break-words text-foreground ${changed ? "rounded bg-amber-500/10 p-2 ring-1 ring-amber-200" : ""}`;
                        return (
                          <div key={label} className="col-span-2 grid grid-cols-2 gap-x-3 gap-y-1 border-b border-gray-100 pb-2 last:border-0 last:pb-0">
                            <dt className="col-span-2 text-xs font-medium text-muted-foreground">{label}</dt>
                            <dd className={value}>{draft || "—"}</dd>
                            <dd className={value}>{saved || "—"}</dd>
                          </div>
                        );
                      })}
                    </dl>
                  </div>

                  {conflict.blockReason ? (
                    <p>{conflict.blockReason}</p>
                  ) : conflict.acknowledged ? (
                    <p>
                      Saving now will replace the version shown above with your draft.
                    </p>
                  ) : (
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={acknowledgeLatestRevision}
                        disabled={submitting}
                      >
                        I reviewed the saved changes
                      </Button>
                      <span>Saving will replace the version shown above with your draft.</span>
                    </div>
                  )}
                </AlertDescription>
              )}
            </Alert>
          )}

          {/* Info Alert */}
          <Alert variant="default" className="border-blue-500/50 bg-blue-500/5">
            <Info className="h-4 w-4 text-blue-600" />
            <AlertDescription className="text-sm text-blue-700">
              {isEdit
                ? "Check that the cited sources support this fact before marking it verified."
                : "Check the cited sources before creating this fact. New facts are marked verified."}
            </AlertDescription>
          </Alert>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={onCancel}
              disabled={submitting}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={submitting || conflictBlocksSubmit}>
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                  {isEdit ? "Updating..." : "Creating..."}
                </>
              ) : (
                <>{isEdit ? "Update Fact" : "Create Fact"}</>
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
};
