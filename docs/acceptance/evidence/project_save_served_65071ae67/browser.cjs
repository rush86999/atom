const fs=require('fs'),path=require('path'),cp=require('child_process');
const root=process.env.PROJECT_SOURCE_ROOT,world=process.env.PROJECT_BROWSER_WORLD,front=process.env.PROJECT_FRONTEND,back=process.env.NEXT_PUBLIC_API_URL;
const {chromium,expect}=require(path.join(root,'frontend-nextjs/node_modules/@playwright/test'));
const harness=__dirname;const snapshot=()=>JSON.parse(cp.execFileSync('/usr/local/bin/python3.11',[path.join(harness,'snapshot.py'),path.join(world,'world.db')],{encoding:'utf8'}));
(async()=>{let browser,page;const obs={source:process.env.PROJECT_SOURCE_SHA,profile:'existing Full test configuration; default Core unchanged',requests:[],phase:'starting'};
try{
 browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-default-apps','--no-first-run']});
 const context=await browser.newContext({viewport:{width:1440,height:1100}});page=await context.newPage();page.setDefaultTimeout(30000);
 await page.route('**/*',route=>{const u=new URL(route.request().url());return [new URL(front).origin,new URL(back).origin].includes(u.origin)?route.continue():route.abort();});
 obs.initial_source=await (await page.request.get(back+'/_source')).json();
 await page.goto(front+'/login?callbackUrl=%2Ftasks',{waitUntil:'domcontentloaded',timeout:120000});
 await page.getByTestId('login-email-input').fill('project-browser@example.invalid');await page.getByTestId('login-password-input').fill(process.env.PROJECT_BROWSER_PASSWORD);await page.getByTestId('login-submit-button').click();
 await expect(page).toHaveURL(/\/tasks(?:$|\?)/,{timeout:90000});await expect(page.getByText('Task Management',{exact:true})).toBeVisible({timeout:90000});
 obs.identity=await page.evaluate(async()=>{const token=localStorage.getItem('auth_token')||localStorage.getItem('token');const r=await fetch('/api/auth/me',{headers:token?{Authorization:'Bearer '+token}:{}});const b=await r.json();return {status:r.status,id:b.id,workspace_id:b.workspace_id,tenant_id:b.tenant_id,role:b.role};});
 if(obs.identity.status!==200||obs.identity.id!=='project-browser-owner')throw new Error('Actual current principal not verified');
 let saves=0,firstRequest;
 await page.route('**/api/v1/projects',async route=>{const r=route.request();if(r.method()!=='POST')return route.continue();saves++;const body=r.postDataJSON();obs.requests.push({kind:'save',body});
  if(saves===1){firstRequest=body;const response=await route.fetch({maxRedirects:0});const b=await response.json();if(response.status()!==200||b.verification?.status!=='verified')throw new Error('Original actual commit did not verify');obs.first_commit={status:response.status(),project_id:b.project.id,operation_id:b.operation_id,verification:b.verification};return route.abort('failed');}
  return route.continue();});
 await page.getByRole('button',{name:/new project/i}).click();await page.getByPlaceholder('Project name').fill('Recovered after lost confirmation');await page.getByPlaceholder('Project description').fill('Synthetic original request');await page.getByRole('button',{name:'Create Project',exact:true}).click();
 await expect(page.getByRole('button',{name:'Check original project save'})).toBeVisible({timeout:30000});await page.waitForTimeout(1000);
 obs.after_loss=snapshot();if(obs.after_loss.projects.length!==1||obs.after_loss.receipts.length!==1)throw new Error('Original commit counts wrong');
 await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByRole('button',{name:'Check original project save'})).toBeVisible({timeout:90000});
 obs.retained_before_restart=await page.evaluate(()=>Object.fromEntries(Object.entries(sessionStorage).filter(([k])=>k.startsWith('atom.project.write.'))));
 await page.screenshot({path:path.join(world,'retained-after-reload.png'),fullPage:true});fs.writeFileSync(path.join(world,'READY_FOR_RESTART.json'),JSON.stringify({operation_id:firstRequest.operation_id,counts:obs.after_loss}));
 for(let i=0;i<120&&!fs.existsSync(path.join(world,'RESTARTED.json'));i++)await page.waitForTimeout(500);
 if(!fs.existsSync(path.join(world,'RESTARTED.json')))throw new Error('Fresh backend process did not arrive');
 obs.restarted_source=await (await page.request.get(back+'/_source')).json();if(obs.restarted_source.pid===obs.initial_source.pid||obs.restarted_source.source!==obs.initial_source.source)throw new Error('Restart identity not proved');
 let checks=0;page.on('request',r=>{if(r.method()==='POST'&&new URL(r.url()).pathname.endsWith('/reconcile')){checks++;obs.requests.push({kind:'read_only_check',body:r.postDataJSON()});}});
 await page.getByRole('button',{name:'Check original project save'}).click();await expect(page.getByRole('button',{name:'Check original project save'})).toHaveCount(0,{timeout:30000});
 obs.after_recovery=snapshot();if(saves!==1||checks!==1||obs.after_recovery.projects.length!==1||obs.after_recovery.receipts.length!==1)throw new Error('Read-only recovery dispatched a duplicate');
 await expect(page.getByText('Recovered after lost confirmation',{exact:true})).toBeVisible();await page.screenshot({path:path.join(world,'original-confirmed-after-restart.png'),fullPage:true});
 let dropped=true,secondBodies=[];
 await page.unroute('**/api/v1/projects');await page.route('**/api/v1/projects',async route=>{if(route.request().method()!=='POST')return route.continue();const b=route.request().postDataJSON();secondBodies.push(b);obs.requests.push({kind:'second_save',body:b});if(dropped){dropped=false;return route.abort('failed');}return route.continue();});
 await page.getByRole('button',{name:/new project/i}).click();await page.getByPlaceholder('Project name').fill('Explicit original retry');await page.getByRole('button',{name:'Create Project',exact:true}).click();await expect(page.getByRole('button',{name:'Check original project save'})).toBeVisible();
 await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByRole('button',{name:'Check original project save'})).toBeVisible({timeout:90000});await page.getByRole('button',{name:'Check original project save'}).click();await expect(page.getByText('The original save is still unconfirmed. No replacement save was started.')).toBeVisible({timeout:30000});
 obs.after_missing_check=snapshot();if(obs.after_missing_check.projects.length!==1||obs.after_missing_check.receipts.length!==1||secondBodies.length!==1)throw new Error('Missing-original check created work');
 await page.getByRole('button',{name:'Retry original save'}).click();await expect(page.getByRole('button',{name:'Check original project save'})).toHaveCount(0,{timeout:30000});await expect(page.getByText('Explicit original retry',{exact:true})).toBeVisible();
 obs.final=snapshot();if(secondBodies.length!==2||JSON.stringify(secondBodies[0])!==JSON.stringify(secondBodies[1])||obs.final.projects.length!==2||obs.final.receipts.length!==2)throw new Error('Explicit retry did not keep one original identity');
 await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByText('Explicit original retry',{exact:true})).toBeVisible({timeout:90000});await expect(page.getByRole('button',{name:'Check original project save'})).toHaveCount(0);await page.screenshot({path:path.join(world,'two-verified-originals.png'),fullPage:true});obs.passed=true;obs.phase='complete';
}catch(error){obs.passed=false;obs.error=String(error);if(page){obs.current_url=page.url();try{obs.visible_text=(await page.locator('body').innerText()).slice(0,12000);await page.screenshot({path:path.join(world,'failure.private.png'),fullPage:true});}catch{}}throw error;}
finally{fs.writeFileSync(path.join(world,'browser-observations.private.json'),JSON.stringify(obs,null,2));if(browser)await browser.close();}
})().catch(e=>{console.error(String(e));process.exitCode=1;});
