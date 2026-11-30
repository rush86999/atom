/** Real retry interceptor plus production learning helpers, without network. */
const mockInstance: any = jest.fn();
mockInstance.post = jest.fn();
mockInstance.interceptors = {request:{use:jest.fn()},response:{use:jest.fn()}};
jest.mock('axios',()=>({create:jest.fn(()=>mockInstance),default:{create:jest.fn(()=>mockInstance)}}));
jest.mock('@lifeomic/attempt',()=>({retry:jest.fn(async(action:any)=>action())}));
import * as learning from '@/lib/conversation-learning-api';
import { retry } from '@lifeomic/attempt';
const retryRejected=mockInstance.interceptors.response.use.mock.calls[0][1];
const cases: [string,()=>Promise<unknown>][] = [
 ['create',()=>learning.createLearningCandidate({thread_id:'thread',agent_id:'agent',proposed_lesson:'lesson'})],
 ['revise',()=>learning.reviseLearningCandidate('thread','candidate',{expected_revision:1})],
 ['resolve',()=>learning.resolveLearningDependency('thread','candidate',{dependency_id:'dep',expected_revision:1})],
 ['confirm',()=>learning.confirmLearningCandidate('thread','candidate','reviewer',1)],
 ['promote',()=>learning.promoteLearningCandidate('thread','candidate','reviewer',1,'digest')],
 ['apply',()=>learning.applyLearningCandidate('thread','candidate',[])],
 ['reject',()=>learning.rejectLearningCandidate('thread','candidate','reviewer','reason','email',1)],
];
test.each(cases)('%s never re-dispatches an unconfirmed write',async(_name,invoke)=>{
 jest.spyOn(console,'error').mockImplementation(()=>{});
 (retry as jest.Mock).mockImplementation(async(action:any)=>action());
 let effects=0;
 mockInstance.mockImplementation(async()=>{effects++;return{data:{}};});
 mockInstance.post.mockImplementation((url:string,_body:unknown,options:any)=>{
  effects++;
  return retryRejected({message:'Unconfirmed',code:'ERR_BAD_RESPONSE',config:{url,method:'post',...options},
   response:{status:503,data:{detail:{error:'LEARNING_WRITE_UNCONFIRMED',do_not_repeat:true,verification:{effect:'unknown'}}}}});
 });
 let rejected=false;try{await invoke();}catch{rejected=true;}
 expect(effects).toBe(1);expect(rejected).toBe(true);
 jest.restoreAllMocks();
});
