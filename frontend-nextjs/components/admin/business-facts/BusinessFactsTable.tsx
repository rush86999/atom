import React, { useState } from "react";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Edit, Trash2, FileText, Globe, Calendar } from "lucide-react";
import { CitationViewer } from "./CitationViewer";
import { FactHistory } from "./FactHistory";
import { VerificationStatusBadge } from "./VerificationStatusBadge";
import type { BusinessFact } from "@/types/jit-verification";

interface BusinessFactsTableProps {
  facts: BusinessFact[];
  onEdit: (fact: BusinessFact) => void;
  onDelete: (fact: BusinessFact) => void;
}

/**
 * Business Facts Table
 *
 * Displays business facts in a sortable table with actions.
 */
export const BusinessFactsTable: React.FC<BusinessFactsTableProps> = ({
  facts,
  onEdit,
  onDelete,
}) => {
  const [expandedRow, setExpandedRow] = useState<string | null>(null);

  if (facts.length === 0) {
    return (
      <Card>
        <CardContent className="py-12">
          <div className="text-center text-muted-foreground">
            <FileText className="h-12 w-12 mx-auto mb-4 opacity-50" />
            <p className="text-lg font-medium mb-2">No facts found</p>
            <p className="text-sm">
              Try adjusting your filters or create a new business fact
            </p>
          </div>
        </CardContent>
      </Card>
    );
  }

  const formatDate = (value?: string | null): string => {
    if (!value) return "Unknown";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "Unknown";
    return date.toLocaleDateString("en-US", {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  };

  return (
    <Card>
      <CardContent className="p-0">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Fact</TableHead>
              <TableHead>Domain</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Citations</TableHead>
              <TableHead>Last updated</TableHead>
              <TableHead>Created</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {facts.map((fact) => (
              <React.Fragment key={fact.id}>
                <TableRow
                  className="cursor-pointer hover:bg-muted/50"
                  onClick={() => setExpandedRow(expandedRow === fact.id ? null : fact.id)}
                >
                  <TableCell className="max-w-md">
                    <div className="flex items-start gap-2">
                      <FileText className="h-4 w-4 mt-1 flex-shrink-0 text-muted-foreground" />
                      <button
                        type="button"
                        aria-expanded={expandedRow === fact.id}
                        title={fact.fact}
                        className={`block w-full text-left text-sm whitespace-normal break-words ${
                          fact.fact.length > 90 && expandedRow !== fact.id ? "line-clamp-2" : ""
                        }`}
                      >
                        {fact.fact}
                      </button>
                    </div>
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <Globe className="h-3 w-3 text-muted-foreground" />
                      <span className="text-sm">{fact.domain}</span>
                    </div>
                  </TableCell>
                  <TableCell>
                    <VerificationStatusBadge status={fact.verification_status} />
                  </TableCell>
                  <TableCell>
                    <Badge variant="secondary" className="font-mono text-xs">
                      {fact.citations.length}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-1 text-xs text-muted-foreground">
                      <Calendar className="h-3 w-3" />
                      {formatDate(fact.revision)}
                    </div>
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-1 text-xs text-muted-foreground">
                      <Calendar className="h-3 w-3" />
                      {formatDate(fact.created_at)}
                    </div>
                  </TableCell>
                  <TableCell className="text-right">
                    {fact.verification_status === "deleted" ? (
                      <span className="px-2 text-xs text-muted-foreground">
                        Deleted
                      </span>
                    ) : (
                      <div className="flex items-center justify-end gap-2">
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label="Edit fact"
                          onClick={(e) => {
                            e.stopPropagation();
                            onEdit(fact);
                          }}
                        >
                          <Edit className="h-4 w-4" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label="Delete fact"
                          onClick={(e) => {
                            e.stopPropagation();
                            onDelete(fact);
                          }}
                        >
                          <Trash2 className="h-4 w-4 text-destructive" />
                        </Button>
                      </div>
                    )}
                  </TableCell>
                </TableRow>

                {/* Expanded Row - Citation Viewer */}
                {expandedRow === fact.id && (
                  <TableRow>
                    <TableCell colSpan={7} className="bg-muted/30">
                      <div className="py-4 space-y-3">
                        <div>
                          <h4 className="text-sm font-medium mb-1">Reason</h4>
                          <p className="text-sm text-muted-foreground">{fact.reason}</p>
                        </div>
                        <CitationViewer citations={fact.citations} factId={fact.id} />
                        <FactHistory
                          key={`${fact.id}:${fact.revision ?? ""}`}
                          factId={fact.id}
                          currentRevision={fact.revision}
                        />
                      </div>
                    </TableCell>
                  </TableRow>
                )}
              </React.Fragment>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
};
