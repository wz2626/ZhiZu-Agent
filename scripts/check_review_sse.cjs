// Offline browser SSE checks using explicit HTTP doubles; no cloud requests.
const fs=require('node:fs'),path=require('node:path'),http=require('node:http'),assert=require('node:assert/strict');
const {spawn,execFileSync}=require('node:child_process');
const {prepareEvidence}=require('./browser_evidence.cjs');
const root=path.resolve(__dirname,'..'),{output,runtime}=prepareEvidence(root);
const pause=ms=>new Promise(r=>setTimeout(r,ms)),requests=[],checks=[];
const pass=label=>{checks.push(label);console.log('PASS '+label)};
const policy=JSON.parse(execFileSync(path.join(root,'.venv/Scripts/python.exe'),['-c','import json;from backend.app.core.privacy import privacy_policy;print(json.dumps(privacy_policy()))'],{cwd:root,windowsHide:true,encoding:'utf8'}));
const law=JSON.parse(fs.readFileSync(path.join(root,'backend/data/laws/civil_code_lease_703_734.json'),'utf8')).find(x=>x.law_id==='LAW-716');
let mode='sse',edge,cdp,origin,finishHeld,emitHeld;
const review=body=>({status:'success',results:[{clause_id:'C-01',original_clause:body.contract_text.split('\n')[0],risk_level:'HIGH',explanation:'合成风险解释，仅用于浏览器验收。',evidence_ids:['LAW-716'],negotiation_tip:'请核对具体事实。'}],total_risks:1,failure_code:null,reason:null,errors:[],retry_count:0,trace_label:'本次执行回放',trace:[],evidence_by_id:{'LAW-716':{article_no:law.article_no,law_name:law.law_name,content:law.content,source_url:law.source_url,verified_date:law.verified_date}},review_context_id:'browser-sse-fixture'});
function frame(id,event,data){return `id: ${id}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`;}
async function writeChunked(res,text){const bytes=Buffer.from(text);for(let i=0;i<bytes.length;i+=3){res.write(bytes.subarray(i,Math.min(i+3,bytes.length)));await pause(2);}}
async function writeEvent(res,id,event,data){await writeChunked(res,frame(id,event,data));await pause(55);}
const server=http.createServer(async(req,res)=>{
 if(req.url==='/api/health'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify({status:'ok',env_configured:true}));return;}
 if(req.url==='/api/startup/status'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify({instance_id:null,chat_configured:true,embedding_configured:true}));return;}
 if(req.url==='/api/kb/status'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify({state:'ready',is_ready:true,indexed_count:32,embedding_mode:'cloud'}));return;}
 if(req.url==='/api/negotiation/meta'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify({interaction_version:4,practice_epoch:'b'.repeat(32),privacy_policy_version:policy.version,privacy_policy:policy,mode:'fixed_offline',max_rounds:5,scenarios:{}}));return;}
 if(req.url==='/api/negotiation/quote-meta'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify({schema_version:'quote-v1',privacy_policy:policy,limits:{contract_text:5000,landlord_quote:2000,user_goal:300,context_note:1000}}));return;}
 if(req.url==='/api/review/analyze-detailed'){
  let raw='';for await(const chunk of req)raw+=chunk;const body=JSON.parse(raw);requests.push({body,accept:req.headers.accept||''});
  if(mode==='invalid_media'){res.setHeader('Content-Type','application/jsonish');res.end(JSON.stringify(review(body)));return;}
  if(mode==='json'||!req.headers.accept?.includes('text/event-stream')){res.setHeader('Content-Type','application/json; charset=utf-8');res.end(JSON.stringify(review(body)));return;}
  res.writeHead(200,{'Content-Type':'text/event-stream; charset=utf-8','Cache-Control':'no-store','X-Accel-Buffering':'no'});
  if(mode==='hold'){
    res.write(frame(1,'input_checked',{policy_version:policy.version}));
    let seq=1;
    emitHeld=event=>res.write(frame(++seq,event,{attempt:1}));
    finishHeld=()=>res.end(frame(++seq,'done',{review:review(body)}));
    return;
  }
  await writeEvent(res,1,'input_checked',{policy_version:policy.version});
  if(mode==='disconnect'){res.destroy();return;}
  await writeEvent(res,2,'configuration_completed',{});
  await writeEvent(res,3,'retrieval_completed',{count:1,candidates:[{evidence_id:law.law_id,article_no:law.article_no,law_name:law.law_name,content:law.content,source_url:law.source_url,verified_date:law.verified_date}]});
  await writeEvent(res,4,'generation_started',{attempt:1});
  await writeEvent(res,5,'reasoning_started',{attempt:1});
  await writeEvent(res,6,'content_started',{attempt:1});
  await writeEvent(res,7,'critic_started',{attempt:1});
  await writeEvent(res,8,'done',{review:review(body)});res.end();return;
 }
 if(req.url.startsWith('/vendor/')){res.setHeader('Content-Type','application/javascript');res.end(fs.readFileSync(path.join(root,'frontend-web',req.url.slice(1))));return;}
 if(req.url==='/favicon.ico'){res.statusCode=204;res.end();return;}
 res.setHeader('Content-Type','text/html; charset=utf-8');res.end(fs.readFileSync(path.join(root,'frontend-web/index.html')));
});
class CDP{
 constructor(ws){this.ws=ws;this.id=0;this.pending=new Map();this.errors=[];this.external=[];
  ws.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id&&this.pending.has(m.id)){const p=this.pending.get(m.id);this.pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}
   if(m.method==='Runtime.exceptionThrown')this.errors.push(m.params.exceptionDetails);
   if(m.method==='Fetch.requestPaused'){const {requestId,request}=m.params;if(request.url.startsWith(origin+'/'))void this.send('Fetch.continueRequest',{requestId});else{this.external.push(request.url);void this.send('Fetch.failRequest',{requestId,errorReason:'BlockedByClient'});}}
  });}
 send(method,params={}){const id=++this.id;return new Promise((resolve,reject)=>{this.pending.set(id,{resolve,reject});this.ws.send(JSON.stringify({id,method,params}));});}
 async evaluate(expression){const r=await this.send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;}
}
const ev=s=>cdp.evaluate(s);
async function until(expression,label){for(let i=0;i<180;i++){if(await ev(expression))return;await pause(50);}throw Error('Timed out '+label);}
async function click(selector){await ev('document.querySelector('+JSON.stringify(selector)+').click()');await pause(35);}
async function fill(value){await ev(`(()=>{const e=document.getElementById('contract-input');e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('input',{bubbles:true}));})()`);await pause(40);}
(async()=>{
 await new Promise(r=>server.listen(0,'127.0.0.1',r));origin='http://127.0.0.1:'+server.address().port;
 const profile=path.join(runtime,'edge-profile');edge=spawn('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',['--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-extensions','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],{windowsHide:true,stdio:'ignore'});
 let port;for(let i=0;i<150;i++){try{port=Number(fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0]);break;}catch{}await pause(100);}assert.ok(port);
 const target=await(await fetch('http://127.0.0.1:'+port+'/json/new?about:blank',{method:'PUT'})).json();const ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(r=>ws.addEventListener('open',r,{once:true}));cdp=new CDP(ws);
 await cdp.send('Runtime.enable');await cdp.send('Page.enable');await cdp.send('Network.enable');await cdp.send('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});
 await cdp.send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});await cdp.send('Page.navigate',{url:origin});
 // The unmounted HTML also contains this button. Filling it before Vue
 // installs the input listener loses the synthetic edit on first render.
 await until('document.querySelector("#workspace-app[data-v-app] #analyze-contract")','Vue mounted');
 assert.equal(await ev('document.querySelector("#input-hint span").textContent'),'本机按规则遮蔽手机号、身份证号、姓名和详细地址，可能遗漏，请核对正文。');
 await fill('房屋租赁合同\n租客未经房东同意擅自转租房屋。');
 assert.ok(await ev('document.getElementById("contract-input").value.includes("转租房屋")'));
 await until('!document.getElementById("analyze-contract").disabled','privacy ready');
 await ev('document.getElementById("analyze-contract").click();document.getElementById("analyze-contract").click()');
 await until('document.querySelector(".review-candidates") && document.querySelector(".review-candidates").textContent.includes("本次召回 1 条")','candidates arrive before final');
 assert.equal(await ev('document.querySelectorAll("#risk-items [data-clause]").length'),0);
 await until('document.querySelector(".analysis-wait").textContent.includes("AI 正在深度推理")','reasoning stage');
 await click('.review-candidates>summary');
 assert.equal(await ev('document.querySelector(".review-candidates").open'),true);
 assert.equal(await ev('document.querySelector(".review-candidates .law-card summary").textContent'),'《民法典》第七百一十六条 · 法条全文');
 assert.equal(await ev('document.querySelector(".review-candidates .law-card .law-body").textContent'),law.content);
 assert.ok(!(await ev('document.body.textContent')).includes('reasoning_content'));
 await until('document.querySelectorAll("#risk-items [data-clause]").length===1','final result');
 assert.equal(requests.length,1);assert.equal(requests[0].accept,'text/event-stream');
 pass('Chunked UTF-8 SSE shows real stages and candidates before final, with no partial risks or duplicate request');
 await ev('document.getElementById("edit-contract").click()');mode='json';await fill('房屋租赁合同\n第二个 JSON 回退合同。');await click('#analyze-contract');
 await until('document.querySelector("#submitted-document").textContent.includes("第二个 JSON")','JSON fallback completes');
 assert.equal(requests.length,2);
 pass('Application/json responses preserve the legacy completion path');
 await ev('document.getElementById("edit-contract").click()');mode='invalid_media';await fill('房屋租赁合同\n第三个媒体类型错误合同。');await click('#analyze-contract');
 await until('document.querySelector("#dossier .notice-error")','invalid media rejected');
 await pause(200);assert.equal(requests.length,3);assert.ok((await ev('document.querySelectorAll("#risk-items [data-clause]").length'))>=1);
 pass('Nonexact media types fail closed without reposting or replacing the previous review');
 await ev('document.getElementById("edit-contract").click()');mode='disconnect';await fill('房屋租赁合同\n第四个断连合同。');await click('#analyze-contract');
 await until('document.querySelector("#dossier .notice-error")','disconnect error visible');
 await pause(350);assert.equal(requests.length,4);assert.ok((await ev('document.querySelectorAll("#risk-items [data-clause]").length'))>=1);
 pass('Midstream disconnect does not repost and preserves the previous successful review');
 // A new page has no accepted review. Hold the next stream at input_checked
 // so assertions cover the waiting DOM, independent of the machine's speed.
 await cdp.send('Page.navigate',{url:origin+'/?fresh'});
 await until('location.search==="?fresh" && document.querySelector("#workspace-app[data-v-app] #load-sample:enabled")','fresh workspace');
 const submit=async(text,nextMode)=>{
   mode=nextMode;await fill(text);await click('#analyze-contract');
   if(nextMode==='hold')await until('document.querySelector(".analysis-wait")?.innerText.includes("合同与隐私检查已完成")','held stream');
 };
 const snapshot=()=>ev('document.querySelector("#submitted-document").textContent');
 const label=()=>ev('document.querySelector(".review-snapshot").innerText');
 const first='第一份租赁合同，租期为十二个月。',second='第二份租赁合同，租金按月结算。';
 await submit('首次失败的劳动合同，非租赁正文。','disconnect');
 await until('document.querySelector("#dossier .notice-error")','first request fails');
 await submit(first,'hold');
 assert.equal(await snapshot(),first);
 assert.equal(await ev('document.querySelector("#dossier .notice-warn")?.innerText.includes("旧版")??false'),false);
 assert.doesNotMatch(await label(),/第 \d+ 次分析/);
 await click('#edit-contract');await fill('未提交的另一份租赁合同编辑内容。');
 assert.equal(await snapshot(),first);
 finishHeld();
 await until('document.querySelectorAll(".dossier-head-actions option").length===1 && document.querySelector(".risk-select")','first accepted result');
 await submit(second,'hold');
 assert.equal(await snapshot(),first);
 assert.match(await label(),/正在审查.*新版本.*当前正文和结果来自第 1 次分析/);
 assert.ok(await ev('document.querySelector(".risk-select").textContent.includes("第一份租赁合同")'));
 const waiting=()=>ev('document.querySelector(".analysis-wait").innerText');
 const hint='document.querySelector(".review-reasoning-hint")';
 emitHeld('generation_started');
 await until('document.querySelector(".analysis-wait").innerText.includes("正在请求模型")','request stage');
 await pause(2100);
 emitHeld('reasoning_started');
 await until('document.querySelector(".analysis-wait").innerText.includes("AI 正在深度推理")','held reasoning');
 assert.equal(await ev('!!'+hint),false);
 await pause(13200);
 assert.equal(await ev('!!'+hint),false,'total elapsed must not trigger the reasoning hint');
 await until('!!'+hint,'long reasoning explanation');
 assert.match(await waiting(),/模型仍在分析合同/);
 assert.match(await waiting(),/深度推理 · 第 1 次/);
 assert.doesNotMatch(await waiting(),/Critic|%|％|剩余|预计|倒计时/);
 emitHeld('content_started');
 await until('document.querySelector(".analysis-wait").innerText.includes("AI 正在整理审查结果")','content stage');
 assert.equal(await ev('!!'+hint),false);
 emitHeld('critic_started');
 await until('document.querySelector(".analysis-wait").innerText.includes("正在进行原句与依据校验")','validation stage');
 assert.match(await waiting(),/原句与依据校验 · 第 1 次/);
 assert.doesNotMatch(await waiting(),/Critic|%|％|剩余|预计|倒计时/);
 assert.equal(await ev('document.querySelectorAll(".review-live-steps li").length'),5);
 pass('Long reasoning hint follows actual SSE stage duration, clears on content and adds no fictional progress');
 finishHeld();
 await until('document.querySelectorAll(".dossier-head-actions option").length===2','second accepted result');
 assert.equal(await snapshot(),second);
 await click('#edit-contract');await submit('第三份租赁合同，协商提前退租。','hold');
 assert.match(await label(),/第 2 次分析/);
 await ev('(()=>{const el=document.querySelector(".dossier-head-actions select");el.selectedIndex=0;el.dispatchEvent(new Event("change"))})()');
 assert.equal(await snapshot(),first);
 assert.match(await label(),/第 1 次分析/);
 finishHeld();
 await until('document.querySelector("#view-ready-review") && !document.querySelector(".analysis-wait")','history choice wins');
 assert.equal(await snapshot(),first);
 assert.equal(requests.length,8);
 pass('Frozen waiting snapshot after first failure, retained successful review and explicit history selection');
 assert.equal(cdp.errors.length,0,JSON.stringify(cdp.errors));assert.equal(cdp.external.length,0);
 fs.writeFileSync(path.join(output,'browser-results.json'),JSON.stringify({passed:checks.length,failed:0,checks,requests:requests.length,external_requests:cdp.external.length,fixture:'explicit HTTP SSE doubles; no cloud'},null,2));
 console.log('Review SSE browser groups passed: '+checks.length);
})().catch(error=>{console.error(error);process.exitCode=1;}).finally(async()=>{if(cdp){try{await cdp.send('Browser.close');}catch{}cdp.ws.close();}if(edge)edge.kill();server.closeAllConnections();server.close();});
