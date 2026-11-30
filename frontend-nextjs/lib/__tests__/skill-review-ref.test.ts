import { rememberSkillReview, loadSkillReview, forgetSkillReview, SkillReviewContext, SkillReviewIntent } from '../skill-review-ref';
const ctx: SkillReviewContext = { principal_id: 'reviewer', tenant_id: 'tenant', workspace_id: null };
const intent: SkillReviewIntent = { candidateId: 'candidate', action: 'approve', version: 'view-one', operationId: 'reviewed-skill-decision:operation-one' };
beforeEach(() => window.localStorage.clear());
it('stores only an opaque locator even if a caller supplies extra business fields', () => {
  expect(rememberSkillReview(ctx, { ...intent, code: 'PRIVATE BUSINESS MATERIAL', result: { price: 42 } } as any)).toBe(true);
  const stored = window.localStorage.getItem(Object.keys(window.localStorage)[0])!;
  expect(JSON.parse(stored)).toEqual(intent);
  expect(stored).not.toContain('PRIVATE BUSINESS');
  expect(stored).not.toContain('price');
});
it('keeps principal, tenant and raw null workspace namespaces separate', () => {
  rememberSkillReview(ctx, intent);
  expect(loadSkillReview({ ...ctx, principal_id: 'other' })).toBeNull();
  expect(loadSkillReview({ ...ctx, tenant_id: 'other' })).toBeNull();
  expect(loadSkillReview({ ...ctx, workspace_id: 'null' })).toBeNull();
  expect(loadSkillReview(ctx)).toEqual(intent);
});
it('a stale confirmation cannot clear a newer operation', () => {
  rememberSkillReview(ctx, intent);
  const newer = { ...intent, operationId: 'reviewed-skill-decision:operation-two' };
  rememberSkillReview(ctx, newer);
  forgetSkillReview(ctx, intent.operationId);
  expect(loadSkillReview(ctx)).toEqual(newer);
});
it('does not retain a traversal-shaped candidate reference', () => {
  expect(rememberSkillReview(ctx, { ...intent, candidateId: '../../admin/users' })).toBe(false);
  expect(loadSkillReview(ctx)).toBeNull();
});
