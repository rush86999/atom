/** Opaque review intention only. The server remains the authority on every use. */
export type SkillReviewContext = {
  principal_id: string;
  tenant_id: string;
  workspace_id: string | null;
};
export type SkillReviewIntent = {
  candidateId: string;
  action: "approve" | "reject";
  version: string;
  operationId: string;
};
export function reviewContext(value: any): SkillReviewContext | null {
  if (!value || typeof value.principal_id !== "string" || !value.principal_id ||
      typeof value.tenant_id !== "string" || !value.tenant_id ||
      !(value.workspace_id === null || typeof value.workspace_id === "string")) return null;
  return { principal_id: value.principal_id, tenant_id: value.tenant_id,
           workspace_id: value.workspace_id };
}
export function sameReviewContext(a: SkillReviewContext | null, b: SkillReviewContext | null): boolean {
  return !!a && !!b && a.principal_id === b.principal_id &&
    a.tenant_id === b.tenant_id && a.workspace_id === b.workspace_id;
}
const key = (ctx: SkillReviewContext) =>
  `atom.skill-review.ref.${JSON.stringify([ctx.principal_id, ctx.tenant_id, ctx.workspace_id])}`;
function parse(raw: string | null): SkillReviewIntent | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw);
    if (!v || typeof v.candidateId !== "string" || !/^[A-Za-z0-9:_-]{1,180}$/.test(v.candidateId) ||
        !["approve", "reject"].includes(v.action) || typeof v.version !== "string" ||
        !v.version || v.version.length > 512 || typeof v.operationId !== "string" ||
        !/^reviewed-skill-decision:[A-Za-z0-9:_-]+$/.test(v.operationId) || v.operationId.length > 180) return null;
    return { candidateId: v.candidateId, action: v.action, version: v.version, operationId: v.operationId };
  } catch { return null; }
}
export function loadSkillReview(ctx: SkillReviewContext): SkillReviewIntent | null {
  try { return parse(window.localStorage.getItem(key(ctx))); } catch { return null; }
}
export function rememberSkillReview(ctx: SkillReviewContext, intent: SkillReviewIntent): boolean {
  const locator = parse(JSON.stringify(intent));
  if (!locator) return false;
  try {
    window.localStorage.setItem(key(ctx), JSON.stringify(locator));
    return loadSkillReview(ctx)?.operationId === intent.operationId;
  } catch { return false; }
}
export function forgetSkillReview(ctx: SkillReviewContext, operationId: string): void {
  try {
    if (loadSkillReview(ctx)?.operationId === operationId) window.localStorage.removeItem(key(ctx));
  } catch { /* A failed removal must never clear a newer intention. */ }
}
