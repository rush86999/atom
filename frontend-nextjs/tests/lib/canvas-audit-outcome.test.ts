import {saveCanvasAudit,saveCanvasAuditReceipt} from '@/lib/canvasAuditSave';
import {apiClient} from '@/lib/api';
jest.mock('@/lib/api',()=>({apiClient:{put:jest.fn(),get:jest.fn()}}));
const put=apiClient.put as jest.Mock;
const get=apiClient.get as jest.Mock;
beforeEach(()=>{put.mockReset();get.mockReset();});
const verified={success:true,canvas_id:'exact-canvas',audit_id:'audit-exact',operation_id:'op-exact',verification:{status:'verified',effect:'committed'}};
it('accepts an exact verified receipt and disables generic transport retries',async()=>{
 put.mockResolvedValue({data:verified});expect(await saveCanvasAudit('exact-canvas','document','Title',{content:'Body'})).toBe(true);
 expect(put.mock.calls[0][2]).toMatchObject({retry:false});
});
it.each([
 {success:true,canvas_id:'exact-canvas'},
 {...verified,canvas_id:'other-canvas'},
 {...verified,verification:{status:'unavailable',effect:'committed'}},
 {...verified,success:false},
])('does not certify malformed, foreign or unverified transport success %#',async(data)=>{
 put.mockResolvedValue({data});await expect(saveCanvasAudit('exact-canvas','document','Title',{content:'Body'})).rejects.toMatchObject({retryable:false});
});
it('keeps a genuine legacy404 fallback distinct',async()=>{
 put.mockRejectedValue({response:{status:404}});expect(await saveCanvasAudit('exact-canvas','document','Title','Body')).toBe(false);
});
it.each([
 {code:'ERR_NETWORK',message:'sensitive sentinel'},
 {response:{status:503,data:{replay:'do_not_repeat',verification:{effect:'unknown'}}},message:'sensitive sentinel'},
 {response:{status:200,data:{verification:{status:'refuted',effect:'committed'}}},message:'sensitive sentinel'},
])('blocks uncertain failures without exposing raw details %#',async(error)=>{
 put.mockRejectedValue(error);
 try{await saveCanvasAudit('exact-canvas','document','Title','Body');throw new Error('expected failure');}
 catch(e:any){expect(e.retryable).toBe(false);expect(e.message).not.toContain('sensitive sentinel');}
});
it('a contradictory404 with unknown effect cannot authorize legacy fallback',async()=>{
 put.mockRejectedValue({response:{status:404,data:{replay:'do_not_repeat',verification:{effect:'unknown'},operation_id:'original-operation'}}});
 await expect(saveCanvasAudit('exact-canvas','document','Title','Body')).rejects.toMatchObject({retryable:false,operationId:'original-operation'});
});
it('does not coerce numeric or aliased identifiers into receipt identity',async()=>{
 put.mockRejectedValue({response:{status:503,data:{operation_id:77,auditId:'alias-only'}}});
 try{await saveCanvasAudit('exact-canvas','document','Title','Body');throw new Error('expected failure');}
 catch(e:any){expect(e.retryable).toBe(false);expect(e.operationId).toBeUndefined();expect(e.auditId).toBeUndefined();}
});

it.each(['Body', [['Part','Quantity'],['A',2]], {body:'Draft',to:'buyer@example.com'}])('confirms manual type writes through the same JSON and no-retry contract %#',async(content)=>{
 put.mockResolvedValue({data:verified});
 expect(await saveCanvasAudit('exact-canvas','markdown','Title',content,{retype:true})).toBe(true);
 expect(put).toHaveBeenCalledTimes(1);
 const [url,body,config]=put.mock.calls[0];
 expect(new URL(url,'http://localhost').searchParams.get('retype')).toBe('true');
 expect(body).toBe(JSON.stringify(content));
 expect(config).toMatchObject({retry:false,headers:{'Content-Type':'application/json'}});
});
it('does not mark ordinary edits as manual type changes',async()=>{
 put.mockResolvedValue({data:verified});await saveCanvasAudit('exact-canvas','document','Title','Body');
 expect(new URL(put.mock.calls[0][0],'http://localhost').searchParams.has('retype')).toBe(false);
});

it('returns the exact receipt and URL-encodes the supplied prior revision without normalizing it',async()=>{
 put.mockResolvedValue({data:verified});
 expect(await saveCanvasAuditReceipt('exact-canvas','document','Title','Body',{expectedPriorAuditId:' prior/opaque?0 '})).toEqual({auditId:'audit-exact',operationId:'op-exact'});
 expect(put).toHaveBeenCalledTimes(1);
 expect(new URL(put.mock.calls[0][0],'http://localhost').searchParams.get('expected_prior_audit_id')).toBe(' prior/opaque?0 ');
 expect(put.mock.calls[0][2].retry).toBe(false);
});
it.each([undefined,'',71,{}])('refuses a receipt with missing or malformed audit identity %#',async(audit_id)=>{
 put.mockResolvedValue({data:{...verified,audit_id}});
 await expect(saveCanvasAuditReceipt('exact-canvas','document','Title','Body')).rejects.toMatchObject({retryable:false});
 expect(put).toHaveBeenCalledTimes(1);
});
it.each(['',17,null])('refuses invalid explicit prior identity before dispatch %#',async(expectedPriorAuditId)=>{
 await expect(saveCanvasAuditReceipt('exact-canvas','document','Title','Body',{expectedPriorAuditId:expectedPriorAuditId as any})).rejects.toMatchObject({retryable:false});
 expect(put).not.toHaveBeenCalled();
});

it.each([true, false])("uses one read to recover a sheet save after a lost reply (%s)", async (matches) => {
 const options = { expectedPriorAuditId: "prior-audit", recoverUnconfirmed: true };
 put.mockRejectedValue(new Error("transport interrupted"));
 get.mockImplementation(async (url: string) => {
  const original = new URL(put.mock.calls[0][0], "http://localhost");
  const id = original.searchParams.get("operation_id");
  expect(id).toMatch(/^web-canvas-[0-9a-f]{32}$/);
  expect(url).toBe(`/api/canvas/exact-canvas/update-operations/${id}`);
  expect(original.searchParams.get("expected_prior_audit_id")).toBe("prior-audit");
  return {status: 200, data: {...verified, operation_id: matches ? id : "different-operation"}};
 });

 const save = saveCanvasAuditReceipt("exact-canvas", "sheet", "Title", [["value"]], options);
 if (matches) {
  await expect(save).resolves.toMatchObject({auditId: "audit-exact"});
 } else {
  await expect(save).rejects.toMatchObject({retryable: false});
 }
 expect(put).toHaveBeenCalledTimes(1);
 expect(put.mock.calls[0][2].retry).toBe(false);
 expect(get).toHaveBeenCalledTimes(1);
 expect(get.mock.calls[0][1]).toEqual({retry: false});
});
