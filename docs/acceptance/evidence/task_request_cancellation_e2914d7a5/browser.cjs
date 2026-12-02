const fs=require('fs'),path=require('path'),cp=require('child_process');
const root=process.env.TASK_SOURCE_ROOT,world=process.env.TASK_BROWSER_WORLD,front=process.env.TASK_FRONTEND,back=process.env.NEXT_PUBLIC_API_URL;
const {chromium,expect}=require(path.join(root,'frontend-nextjs/node_modules/@playwright/test'));
const snapshot=()=>JSON.parse(cp.execFileSync('/usr/local/bin/python3.11',[path.join(__dirname,'snapshot.py'),path.join(world,'world.db')],{encoding:'utf8'}));
(async()=>{let browser,page;const obs={source:process.env.TASK_SOURCE_SHA,profile:'existing Full test configuration; default Core unchanged',requests:[],responses:[],phase:'starting'};
try{
 browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-default-apps','--no-first-run']});
 const context=await browser.newContext({viewport:{width:1440,height:1100}});page=await context.newPage();page.setDefaultTimeout(30000);
 page.on('response',async response=>{if(new URL(response.url()).pathname.endsWith('/reconcile')){try{obs.responses.push({status:response.status(),body:await response.json()});}catch{}}});
 await page.route('**/*',route=>{const u=new URL(route.request().url());return [new URL(front).origin,new URL(back).origin].includes(u.origin)?route.continue():route.abort();});
 obs.initial_source=await(await page.request.get(back+'/_source')).json();
 obs.timezone=await page.evaluate(()=>Intl.DateTimeFormat().resolvedOptions().timeZone);
 await page.goto(front+'/login?callbackUrl=%2Ftasks',{waitUntil:'domcontentloaded',timeout:120000});
 await page.waitForLoadState('load');
 await page.waitForFunction(()=>['login-email-input','login-password-input','login-submit-button'].every(id=>{const el=document.querySelector('[data-testid="'+id+'"]');return !!el&&Object.keys(el).some(key=>key.startsWith('__reactProps$'));}));
 const frame=()=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 let loginAttempts=0;page.on('request',r=>{if(r.method()==='POST'&&new URL(r.url()).pathname==='/api/auth/login')loginAttempts++;});
 await page.getByTestId('login-email-input').fill('task-browser@example.invalid');await frame();
 await page.getByTestId('login-password-input').fill(process.env.TASK_BROWSER_PASSWORD);await frame();
 await expect(page.getByTestId('login-email-input')).toHaveValue('task-browser@example.invalid');
 obs.login_prerequisite={react_controls_attached:true,email_stable_before_submit:true};
 await page.getByTestId('login-submit-button').click();
 await expect(page).toHaveURL(/\/tasks(?:$|\?)/,{timeout:90000});await expect(page.getByText('Task Management',{exact:true})).toBeVisible({timeout:90000});
 obs.identity=await page.evaluate(async()=>{const token=localStorage.getItem('auth_token')||localStorage.getItem('token');const r=await fetch('/api/auth/me',{headers:token?{Authorization:'Bearer '+token}:{}});const b=await r.json();return{status:r.status,id:b.id,workspace_id:b.workspace_id,tenant_id:b.tenant_id,role:b.role};});
 if(obs.identity.status!==200||obs.identity.id!=='task-browser-owner')throw Error('Actual current principal not verified');
 obs.credential_submissions=loginAttempts;if(loginAttempts!==1)throw Error('Credential submission count not one');
 const attempt={create:0,update:0,cancel:0,check:0};let blocked=false,droppedCancel=false,droppedOriginal=false;const barriers={};let undeliveredBody;
 await page.route('**/api/v1/tasks**',async route=>{
  const r=route.request(),method=r.method(),pathname=new URL(r.url()).pathname;
  if(method==='GET')return route.continue();
  const body=r.postDataJSON();obs.requests.push({method,path:pathname,body});
  if(pathname.endsWith('/reconcile')){attempt.check++;return route.continue();}
  if(pathname.endsWith('/cancel')){
   attempt.cancel++;
   if(undeliveredBody&&body.request.operation_id===undeliveredBody.operation_id&&!droppedCancel){
    droppedCancel=true;const response=await route.fetch({maxRedirects:0}),b=await response.json();
    if(response.status()!==200||b.cancelled!==true||b.verification?.status!=='verified')throw Error('Cancellation must actually commit before response loss');
    obs.lost_cancellation={status:response.status(),body:b};await route.abort('failed');barriers.cancel=true;return;
   }
   return route.continue();
  }
  if(method==='POST'&&pathname==='/api/v1/tasks'){
   attempt.create++;
   if(body.title==='Undelivered original'&&!blocked){blocked=true;undeliveredBody=body;await route.abort('failed');barriers.blocked=true;return;}
   if(body.title==='Already completed original'&&!droppedOriginal){
    droppedOriginal=true;const response=await route.fetch({maxRedirects:0}),b=await response.json();
    if(response.status()!==200||b.verification?.status!=='verified')throw Error('Original must actually commit before response loss');
    obs.completed_original={status:response.status(),body:b};await route.abort('failed');barriers.original=true;return;
   }
  }
  if(method==='PUT')attempt.update++;
  return route.continue();
 });
 const waitBarrier=async key=>{for(let i=0;i<300&&!barriers[key];i++)await page.waitForTimeout(100);if(!barriers[key])throw Error('Missing actual transport barrier '+key);};
 const create=async title=>{await page.getByRole('button',{name:'New Task',exact:true}).click();await page.getByTestId('task-title').fill(title);await page.locator('input[type="date"]').fill('2031-05-06');await expect(page.getByTestId('task-form')).toHaveAttribute('aria-busy','false');await page.getByTestId('task-submit').click();};
 const close=async()=>{await page.getByRole('dialog').getByRole('button',{name:'Cancel',exact:true}).click();};
 const discard=()=>page.getByRole('button',{name:'Discard pending task request',exact:true}).click();
 const settled=()=>expect(page.getByRole('button',{name:'Check original task operation'})).toHaveCount(0,{timeout:30000});
 const api=async(method,url,body)=>page.evaluate(async({method,url,body})=>{
  const token=localStorage.getItem('auth_token')||localStorage.getItem('token');const r=await fetch(url,{method,headers:{'Content-Type':'application/json',Authorization:'Bearer '+token},body:JSON.stringify(body)});return{status:r.status,body:await r.json()};
 },{method,url,body});
 await create('Stale edit seed');await settled();await expect(page.getByRole('dialog')).toHaveCount(0,{timeout:30000});obs.seed=snapshot();
 if(obs.seed.tasks.length!==1||obs.seed.receipts.length!==1)throw Error('Seed counts differ');
 const seed=obs.seed.tasks[0].id;
 await page.getByText('Stale edit seed',{exact:true}).first().click();await page.getByTestId('task-title').fill('Refused stale edit');
 const peer=await api('PUT','/api/v1/tasks/'+encodeURIComponent(seed),{title:'Peer winner preserved'});if(peer.status!==200)throw Error('Peer write did not verify');
 obs.peer={status:peer.status,operation_id:peer.body.operation_id,verification:peer.body.verification};
 const staleResponse=page.waitForResponse(r=>r.request().method()==='PUT'&&new URL(r.url()).pathname==='/api/v1/tasks/'+seed);
 await page.getByTestId('task-submit').click();const stale=await staleResponse;obs.stale={status:stale.status(),body:await stale.json()};
 if(obs.stale.status!==409||obs.stale.body.error_code!=='STALE_TARGET')throw Error('Original edit was not refused stale');
 await close();obs.before_stale_discard=snapshot();await discard();await settled();
 await expect(page.getByText('Peer winner preserved',{exact:true}).first()).toBeVisible();obs.after_stale_discard=snapshot();
 if(JSON.stringify(obs.before_stale_discard.tasks)!==JSON.stringify(obs.after_stale_discard.tasks)||obs.after_stale_discard.receipts.length!==3)throw Error('Discard changed peer or omitted cancellation receipt');
 await create('Fresh chosen task');await settled();await expect(page.getByRole('dialog')).toHaveCount(0,{timeout:30000});obs.after_fresh=snapshot();
 if(obs.after_fresh.tasks.length!==2||obs.after_fresh.receipts.length!==4)throw Error('Fresh distinct task not durable');
 await create('Undelivered original');await waitBarrier('blocked');await close();await discard();await waitBarrier('cancel');
 await expect(page.getByText('The request could not be safely discarded. Keep the original and check it again.',{exact:true})).toBeVisible();
 obs.after_cancel_loss=snapshot();if(obs.after_cancel_loss.tasks.length!==2||obs.after_cancel_loss.receipts.length!==5)throw Error('Lost cancellation counts differ');
 await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByRole('button',{name:'Check original task operation'})).toBeVisible({timeout:90000});
 obs.retained_after_loss=await page.evaluate(()=>Object.fromEntries(Object.entries(sessionStorage).filter(([k])=>k.startsWith('atom.task.write.'))));
 fs.writeFileSync(path.join(world,'READY_FOR_RESTART.json'),JSON.stringify({operation_id:undeliveredBody.operation_id}));
 for(let i=0;i<120&&!fs.existsSync(path.join(world,'RESTARTED.json'));i++)await page.waitForTimeout(500);
 if(!fs.existsSync(path.join(world,'RESTARTED.json')))throw Error('Fresh backend missing');
 obs.restarted_source=await(await page.request.get(back+'/_source')).json();if(obs.restarted_source.pid===obs.initial_source.pid||obs.restarted_source.source!==obs.initial_source.source)throw Error('Restart binding differs');
 await page.getByRole('button',{name:'Check original task operation'}).click();await settled();obs.after_cancel_recovery=snapshot();
 if(JSON.stringify(obs.after_cancel_loss)!==JSON.stringify(obs.after_cancel_recovery))throw Error('Read-only cancellation recovery changed rows');
 const late=await api('POST','/api/v1/tasks',undeliveredBody);obs.late_original=late;
 if(late.status!==409||late.body.cancelled!==true||JSON.stringify(snapshot())!==JSON.stringify(obs.after_cancel_loss))throw Error('Late original escaped cancellation');
 await create('Already completed original');await waitBarrier('original');await close();obs.before_committed_discard=snapshot();
 await discard();await settled();await expect(page.getByText('Already completed original',{exact:true}).first()).toBeVisible();obs.final=snapshot();
 if(JSON.stringify(obs.before_committed_discard)!==JSON.stringify(obs.final)||obs.final.tasks.length!==3||obs.final.receipts.length!==6)throw Error('Discard undid committed original or wrote another receipt');
 if(obs.final.tasks.some(t=>t.title==='Refused stale edit'||t.title==='Undelivered original')||!obs.final.tasks.some(t=>t.title==='Peer winner preserved'))throw Error('Rejected material persisted or peer vanished');
 await page.reload({waitUntil:'domcontentloaded'});await settled();await expect(page.getByText('Fresh chosen task',{exact:true}).first()).toBeVisible({timeout:90000});
 await page.screenshot({path:path.join(world,'verified-task-request-cancellation.png'),fullPage:true});
 obs.attempts=attempt;obs.passed=true;obs.phase='complete';
}catch(error){obs.passed=false;obs.error=String(error);if(page){obs.current_url=page.url();try{obs.visible_text=(await page.locator('body').innerText()).slice(0,12000);await page.screenshot({path:path.join(world,'failure.private.png'),fullPage:true});}catch{}}throw error;}
finally{fs.writeFileSync(path.join(world,'browser-observations.private.json'),JSON.stringify(obs,null,2));if(browser)await browser.close();}
})().catch(e=>{console.error(String(e));process.exitCode=1;});
