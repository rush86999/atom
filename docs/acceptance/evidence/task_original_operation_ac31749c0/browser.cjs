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
 let creates=0,updates=0,deletes=0,checks=0;const finished={create:0,update:0,delete:0,blocked:0};obs.committed_before_drop=[];const createBodies=[];
 await page.route('**/api/v1/tasks**',async route=>{
  const r=route.request(),method=r.method(),pathname=new URL(r.url()).pathname;
  if(method==='POST'&&pathname.endsWith('/reconcile')){checks++;obs.requests.push({kind:'read_only_check',body:r.postDataJSON()});return route.continue();}
  if(method==='POST'&&pathname==='/api/v1/tasks'){
   creates++;const body=r.postDataJSON();createBodies.push(body);obs.requests.push({kind:'create',body});
   if(creates===2){await route.abort('failed');finished.blocked++;return;}
   if(creates!==1)return route.continue();
   const response=await route.fetch({maxRedirects:0}),b=await response.json();if(response.status()!==200||b.verification?.status!=='verified')throw Error('Actual original create did not verify');
   obs.first_commit={status:response.status(),task_id:b.task.id,operation_id:b.operation_id,verification:b.verification};obs.committed_before_drop.push({kind:'create',operation_id:b.operation_id,task_id:b.task.id});await route.abort('failed');finished.create++;return;
  }
  if(method==='PUT'||method==='DELETE'){
   if(method==='PUT')updates++;else deletes++;
   const body=r.postDataJSON();obs.requests.push({kind:method==='PUT'?'update':'delete',body,target:pathname.split('/').at(-1)});
   const response=await route.fetch({maxRedirects:0}),b=await response.json();if(response.status()!==200||b.verification?.status!=='verified')throw Error('Actual '+method+' did not verify');
   obs.committed_before_drop.push({kind:method==='PUT'?'update':'delete',operation_id:b.operation_id,task_id:b.task?.id||b.deleted});await route.abort('failed');finished[method==='PUT'?'update':'delete']++;return;
  }
  return route.continue();
 });
 const completed=async kind=>{for(let i=0;i<300&&!finished[kind];i++)await page.waitForTimeout(100);if(!finished[kind])throw Error('Original commit/drop barrier not completed: '+kind);};
 const newTask=async title=>{await page.getByRole('button',{name:'New Task',exact:true}).click();await page.getByTestId('task-title').fill(title);await page.locator('input[type="date"]').fill('2031-05-06');await page.getByTestId('task-submit').click();await expect(page.getByRole('button',{name:'Check original task operation'})).toBeVisible();};
 const inspect=async()=>{await page.getByRole('button',{name:'Check original task operation'}).click();await expect(page.getByRole('button',{name:'Check original task operation'})).toHaveCount(0,{timeout:30000});};
 await newTask('Recovered original task');await completed('create');obs.after_loss=snapshot();
 if(obs.after_loss.tasks.length!==1||obs.after_loss.receipts.length!==1)throw Error('Create loss counts wrong');
 await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByRole('button',{name:'Check original task operation'})).toBeVisible({timeout:90000});
 obs.retained_before_restart=await page.evaluate(()=>Object.fromEntries(Object.entries(sessionStorage).filter(([k])=>k.startsWith('atom.task.write.'))));
 await page.screenshot({path:path.join(world,'retained-task-after-reload.png'),fullPage:true});fs.writeFileSync(path.join(world,'READY_FOR_RESTART.json'),JSON.stringify({operation_id:createBodies[0].operation_id}));
 for(let i=0;i<120&&!fs.existsSync(path.join(world,'RESTARTED.json'));i++)await page.waitForTimeout(500);
 if(!fs.existsSync(path.join(world,'RESTARTED.json')))throw Error('Fresh backend did not arrive');
 obs.restarted_source=await(await page.request.get(back+'/_source')).json();if(obs.restarted_source.pid===obs.initial_source.pid||obs.restarted_source.source!==obs.initial_source.source)throw Error('Restart identity not proved');
 await inspect();obs.after_recovery=snapshot();if(creates!==1||checks!==1||JSON.stringify(obs.after_loss)!==JSON.stringify(obs.after_recovery))throw Error('Read-only recovery changed original rows');
 await expect(page.locator('body')).toContainText('May 6');
 await page.screenshot({path:path.join(world,'task-confirmed-after-restart.png'),fullPage:true});
 await newTask('Explicit original task retry');await completed('blocked');await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByRole('button',{name:'Check original task operation'})).toBeVisible({timeout:90000});
 await page.getByRole('button',{name:'Check original task operation'}).click();await expect(page.getByText('The original task operation is not confirmed. Check it before starting another.',{exact:true})).toBeVisible();
 obs.after_missing_check=snapshot();if(creates!==2||checks!==2||JSON.stringify(obs.after_missing_check)!==JSON.stringify(obs.after_loss))throw Error('Missing-original inspection created work');
 await page.getByRole('button',{name:'Retry original task operation'}).click();await expect(page.getByRole('button',{name:'Check original task operation'})).toHaveCount(0,{timeout:30000});
 obs.after_explicit_retry=snapshot();if(creates!==3||JSON.stringify(createBodies[1])!==JSON.stringify(createBodies[2])||obs.after_explicit_retry.tasks.length!==2||obs.after_explicit_retry.receipts.length!==2)throw Error('Explicit original retry duplicated or changed material');
 await page.getByText('Recovered original task',{exact:true}).first().click();await page.getByTestId('task-title').fill('Revised original task');await page.getByTestId('task-submit').click();await expect(page.getByRole('button',{name:'Check original task operation'})).toBeVisible();
 await completed('update');obs.after_update_loss=snapshot();await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByRole('button',{name:'Check original task operation'})).toBeVisible({timeout:90000});await inspect();obs.after_update_recovery=snapshot();
 if(updates!==1||checks!==3||JSON.stringify(obs.after_update_loss)!==JSON.stringify(obs.after_update_recovery)||obs.after_update_recovery.receipts.length!==3)throw Error('Update recovery repeated or changed a write');
 const upcoming=page.getByText('Explicit original task retry',{exact:true}).last().locator('xpath=ancestor::div[contains(@class,"justify-between")][1]');
 await upcoming.locator('button').filter({has:page.locator('svg.lucide-trash')}).click();await expect(page.getByRole('button',{name:'Check original task operation'})).toBeVisible();
 await completed('delete');obs.after_delete_loss=snapshot();await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByRole('button',{name:'Check original task operation'})).toBeVisible({timeout:90000});await inspect();obs.final=snapshot();
 if(deletes!==1||checks!==4||JSON.stringify(obs.after_delete_loss)!==JSON.stringify(obs.final)||obs.final.tasks.length!==1||obs.final.tasks[0].title!=='Revised original task'||obs.final.receipts.length!==4)throw Error('Deletion recovery repeated or changed original effects');
 await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByText('Revised original task',{exact:true}).first()).toBeVisible({timeout:90000});await expect(page.getByRole('button',{name:'Check original task operation'})).toHaveCount(0);
 await page.screenshot({path:path.join(world,'verified-original-task-operations.png'),fullPage:true});obs.attempts={creates,updates,deletes,checks};obs.passed=true;obs.phase='complete';
}catch(error){obs.passed=false;obs.error=String(error);if(page){obs.current_url=page.url();try{obs.visible_text=(await page.locator('body').innerText()).slice(0,12000);await page.screenshot({path:path.join(world,'failure.private.png'),fullPage:true});}catch{}}throw error;}
finally{fs.writeFileSync(path.join(world,'browser-observations.private.json'),JSON.stringify(obs,null,2));if(browser)await browser.close();}
})().catch(e=>{console.error(String(e));process.exitCode=1;});
