// Node + Playwright (NODE_PATH is supported) + installed Edge. No server or cloud keys.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const root = path.resolve(__dirname, '..');
const clauses = [
  '乙方提前退租需通知甲方。'+'双方核对交接记录。'.repeat(50),
  '乙方应按期返还钥匙。', '房屋维修和水电费由双方协商。',
  '退还押金。','支付租金。','房屋维修。','甲方提前收回房屋。','退房交接。','水费由乙方承担。','未经同意不得转租。'
];
const contract = ['房屋租赁合同甲',...clauses,clauses[3]].join('\n');
const repeated='合同双方应在交房前共同核实全部费用，并保存书面凭证。';
const overlap='双方应核对账单。';
const splitClause='退租时请核对交接记录。\n'+overlap+'未结清费用须列明项目和金额。'.repeat(3);
const oversized='房屋维修责任与费用须逐项确认。'.repeat(110);
const rates='第三条 费用承担\n其中电费按1.2元/度结算，水费按6元/吨结算，物业费由乙方直接向甲方按月缴纳。';
const cleaning='租赁期满退房时，无论房屋整洁程度如何，甲方统一从押金中扣除800元作为深度保洁及墙面折旧费。';
const drafts=[
  ['月租2500元。','可以转租。','维修由甲方承担。','退房交接。','钥匙须返还。','联系方式***。','费用为1 200元。','违约金10%。','仅旧稿有此条。','付款日为5日。','清点家具。'],
  ['月租3500元。','不可以转租。','退房交接。','维修由甲方\n承担。','钥匙须返还。','联系方式***。','费用为1200元。','违约金10元。','新增水费约定。','付款日为6日。','清点家具。'],
  ['另一个出租人提供的房屋租赁合同。','本处不含家具。'],
  [repeated,oversized,splitClause,overlap,rates,cleaning]
];
const topics = ['提前退租','合同约定','合同约定','押金退还','租金支付','房屋维修','提前收房','退房交接','费用承担','转租约定','合同约定'];
const results = [...clauses,'没有定位的合同原句'.repeat(30)].map((original_clause,i)=>({
  clause_id:'C-'+String(i+1).padStart(2,'0'), original_clause, risk_level:['HIGH','MEDIUM','LOW','NONE'][i%4],
  explanation:'合成检查用说明', negotiation_tip:'请核对原文', evidence_ids:[]
}));
const topicCases = [
  ['fixed-rates','水电计价',rates],
  ['fixed-cleaning','固定保洁费',cleaning],
  ['cleaning-only','固定保洁费','甲方统一收取800元保洁费。'],
  ['actual-power','费用承担','电费按供电企业实际账单据实结算。'],
  ['no-rate','费用承担','不得将电费按1.2元/度结算。'],
  ['mixed-rate','合同约定','电费按1.2元/度结算。甲方负责房屋维修。'],
  ['no-cleaning','押金扣减','退房时不得统一从押金中扣除800元保洁费。'],
  ['conditional-cleaning','押金扣减','从押金中扣除实际清洁费，上限800元。'],
  ['mixed-cleaning','合同约定','甲方负责维修。退房时统一从押金中扣除800元保洁费。'],
  ['C-01','交付验收','双方现场核对水、电、燃气底数并签署《房屋及设施交接单》（附件一）后，即视为房屋及全部附属设施均处于完好可用状态。'],
  ['C-02','续租约定','租赁期满乙方有意续租的，须提前45日向甲方提出书面申请，续租租金按届时市场行情由甲方核定；未在上述期限内书面确认的，视为自动放弃同等条件下的优先承租权。'],
  ['C-03','看房配合','租赁期满前30日内，甲方有权随时安排意向租客上门看房，乙方应予以配合，不得无故拒绝。'],
  ['C-04','逾期违约','逾期支付的，每逾期一日按月租金的1%计收滞纳金；'],
  ['C-06','解约腾退','乙方须于收到解约通知后3日内腾退房屋，逾期未搬离的室内遗留物品视为乙方自动放弃所有权，甲方有权自行清理处置。'],
  ['C-07','退房交接','租赁期满或合同正常终止，待双方结清全部费用、房屋验收合格且物业、水电、燃气最终账单全部出账后的30个工作日内，由甲方无息退还乙方。'],
  ['C-09','转租约定','乙方确需提前退租的，提前30日书面告知甲方，可申请办理转租或换租；但新承租人须经甲方审核认可并完成租期无缝衔接，且乙方须支付相当于半个月租金的更名及合同管理服务费。'],
  ['C-10','押金扣减','如未能按上述条件完成衔接的，押金作为违约补偿抵扣，已预付的未居住期间租金待房屋重新出租满一个月后再行核算退还。'],
  ['C-13','押金扣减','退房时乙方应保证房屋及设施恢复至交付时的良好居住状态。如经甲方或甲方指定第三方机构验收，存在墙面发黄、轻微磕碰、厨房油烟残留或整体卫生未达入住标准的，甲方有权委托合作保洁及维修服务商进行深度保洁与局部翻新，实际产生的费用按服务商报价直接从押金中核扣。'],
  ['parallel','合同约定','租金按月支付，维修由甲方负责。'],
  ['parallel-fees','合同约定','房屋维修和水电费由双方协商。'],
  ['parallel-transfer','合同约定','乙方应按时缴租，并负责房屋日常维修。'],
  ['notice','合同约定','甲方应当提前通知乙方。'],
  ['generic','合同约定','双方应当诚信履行本合同。'],
  ['context','合同约定','按照前款约定执行。'],
  ['unspecified','合同约定','由甲方无息退还乙方。'],
  ['delivery-word','合同约定','甲方应按期交付租赁房屋。'],
  ['parallel-repair','合同约定','甲方负责维修房屋。退房时保洁费从押金中扣除。'],
  ['deposit-balance','押金退还','押金用于抵扣欠费，剩余部分返还乙方。'],
  ['rent-penalty','提前退租','乙方提前退租需支付两个月租金作为违约金。'],
  ['permitted','转租约定','可以转租。'],
  ['forbidden','转租约定','不得转租。'],
  ['early','提前收房','甲方不得提前收回房屋。'],
  ['late','逾期违约','不收取逾期付款违约金。'],
  ['repair','房屋维修','维修责任和换新费用均由乙方全额承担。'],
  ['refund','押金退还','物业费和水电费结清后退还押金。'],
  ['balance','押金退还','房屋租赁押金除抵扣应由乙方承担的违约赔偿及欠费外，剩余部分应如数返还给乙方。'],
  ['termination','提前退租','乙方提前退租的，已交剩余租金及押金一律不予退还，且需额外向甲方支付相当于两个月租金的违约金。'],
  ['delivery','交付验收','《房屋交割清单》（见附件一）经甲乙双方交验签字并移交房门钥匙后视为交付完成。'],
];

function checkTopics() {
  const html=fs.readFileSync(path.join(root,'frontend-web/index.html'),'utf8');
  const start=html.indexOf('const riskTopics =');
  const end=html.indexOf('const scenarioGuidance =',start);
  assert.ok(start>=0 && end>start);
  const classify=require('node:vm').runInNewContext(html.slice(start,end)+'\nriskTopic');
  assert.deepEqual(results.map(item=>classify(item.original_clause)),topics);
  for(const [id,expected,text] of topicCases) {
    const actual=classify(text);
    if(process.argv.includes('--topics-only')) console.log(id,actual);
    assert.equal(actual,expected,id);
  }
  console.log('PASS risk topics:',topics.length,'original +',topicCases.length,'additional');
}
checkTopics();
if(process.argv.includes('--topics-only')) return;

const {chromium} = require('playwright');
const policy = JSON.parse(execFileSync(path.join(root,'.venv/Scripts/python.exe'), [
  '-B','-c','import json;from backend.app.core.privacy import privacy_policy;print(json.dumps(privacy_policy()))'
], {cwd:root, windowsHide:true}));
const url = 'https://www.court.gov.cn/zixun/xiangqing/233181.html';
const maintenance=[
  'LAW-713规定：租赁物需要维修时，承租人可以请求出租人在合理期限内维修；出租人未履行的，承租人可以自行维修、费用由出租人负担，因维修影响承租人使用的还应相应减租或延长租期；例外是因承租人过错致使租赁物需要维修时，出租人不承担该维修义务。',
  'LAW-714规定：承租人仅在因保管不善造成租赁物毁损、灭失时承担赔偿责任。',
  '本条却把房屋内全部家电、家具、水电管线及门窗的维修更换费用转由乙方承担，并明确“即便属于正常使用引起的自然损耗，乙方也应负责修复”，把法定由出租人承担的自然损耗维修责任和责任前提（过错、保管不善）一并转给乙方，实质排除乙方的法定维修请求权与费用由出租人负担的规则。'
];
const riskSentences=[
  '本项却允许出租人因个人原因仅提前3日口头通知即收回房屋，实质削弱租期保障。',
  '本约定将正常损耗的维修费用全部转嫁给乙方，责任范围过宽。',
  '该约定实际上排除了租客的维修请求权，需核对。'
];
const liabilityRisks=[
  '本条却规定出租人不承担维修义务。',
  '本条却规定出租人不承担任何违约赔偿责任。',
  '本条却规定甲方无需承担维修义务。',
  '本条却规定房东未承担违约责任。',
  '本条却规定房东提前收房不承担违约责任。',
  '本项却允许房东提前收房且不承担违约赔偿责任。',
  '本条却规定房东提前收房且无需承担违约责任。',
  '本条却规定出租人提前收房免责。',
  '本条却规定非因承租人过错的维修费用均由乙方承担。',
  '本条却规定甲方提前收回房屋未承担违约责任。'
];
const exceptionLines=[
  '本条却规定承租人不承担维修义务。',
  '本条却规定乙方不承担任何违约赔偿责任。',
  '本条却规定房东确认租客无需承担维修义务。',
  '本条却规定“出租人不承担维修义务”。',
  '本条却规定租客无需承担维修费用。',
  '本条却规定乙方未承担违约责任。',
  '本条却规定房东提前收房不免责。',
  '本条却规定因承租人的过错导致损坏时乙方承担维修费用。',
  '本条却因承租人过错致使租赁物需要维修时出租人不承担该维修义务。',
  '本条却规定出租人承担维修责任但法律规定的例外情形除外。',
  '该条款仍要求乙方确认“出租人不承担维修责任”。',
  '本合同却并未加重承租人责任。',
  '本条却未限制乙方的维修请求权。',
  '该合同反而不要求租客承担维修费。',
  '本条却不承担维修费用。',
  '本项却允许出租人提前收回房屋的情形不包括欠费。',
  '“本条却要求乙方承担全部费用。”',
  '本项却允许房东在承租人过错造成损坏后扣除押金，具体情形仍需核对。',
  '本约定将维修责任转由出租人承担。引文“本项却允许甲方提前收回房屋。”',
  '本项却允许甲方核对“提前收回”字样。',
  '《民法典》第七百一十三条规定了维修义务。但因承租人过错导致的情形除外。然而还应核实事实。',
  '引文“前句。本条却要求乙方承担。”（说明。本条却要求乙方承担。）<em>原文 & 示例</em>',
  'LAW-704、LAW-703、LAW-715、LAW-999、XLAW-713、LAW-7130、LAW-713-a、LAW-713_id。'
];
const texts = {tactful:'可以先核对吗？', reasoned:'请提供相关材料。', firm:'请先书面说明。'};
function response(body) {
  const grounds = ['C-001','L-001','C-002','C-003'].map((source_id,i)=>({
    source_id,kind:i===1?'law':'contract',title:'合成依据'+i,application:'请核对具体约定。',
    original_text:i===1?'合成法条占位文本':body.contract_text.split('\n')[[0,0,2,3][i]],
    source_url:i===1?url:null
  }));
  const ids = [[],['L-001','C-001'],['C-003','L-001','C-002','C-001']];
  return {schema_version:'quote-v1',request_id:body.request_id,status:'success',card:{
    breakdown:{landlord_position:'要求核对',assessment:'supported',analysis:'请核对材料。',tactics:[]},
    grounds,clarification_questions:[],replies:Object.fromEntries(Object.entries(texts).map(([tone,text],i)=>
      [tone,{text,best_for:'核对情况',source_ids:ids[i]}]))
  }};
}
async function check(zoom) {
  const base=path.join(root,'.runtime');
  fs.mkdirSync(base,{recursive:true});
  const profile=fs.mkdtempSync(path.join(base,'cards-edge-'));
  let context;
  try {
    fs.mkdirSync(path.join(profile,'Default'));
    fs.writeFileSync(path.join(profile,'Default/Preferences'),JSON.stringify({
      partition:{default_zoom_level:{x:Math.log(zoom)/Math.log(1.2)}}
    }));
    context=await chromium.launchPersistentContext(profile,{channel:'msedge',headless:true,
      viewport:{width:1440,height:900},serviceWorkers:'block'});
    const page=context.pages()[0], errors=[],external=[];
    page.setDefaultTimeout(5000);
    page.on('pageerror',e=>errors.push(e.message));
    const origin='https://fixture.invalid';
    let reviews=0, invalidReply=false, rejectDraft=false, currentPolicy=policy;
    let releaseVue;
    const vueReady=new Promise(resolve=>{releaseVue=resolve});
    await context.route('**/*',async route=>{
      const req=route.request(), u=new URL(req.url()), p=u.pathname;
      if(u.origin===origin){
        if(p.endsWith('vue-3.5.13.global.prod.js'))await vueReady;
        if(p==='/'||['/vendor/vue-3.5.13.global.prod.js','/vendor/tailwindcss-browser-4.1.13.js'].includes(p))
          return route.fulfill({path:path.join(root,'frontend-web',p==='/'?'index.html':p)});
        if(p==='/favicon.ico')return route.fulfill({status:204});
        if(p==='/api/health')return route.fulfill({json:{status:'ok',env_configured:true}});
        if(p==='/api/startup/status')return route.fulfill({json:{chat_configured:true,embedding_configured:true}});
        if(p==='/api/kb/status')return route.fulfill({json:{is_ready:true,indexed_count:32,embedding_mode:'cloud'}});
        if(p==='/api/negotiation/quote-meta')return route.fulfill({json:{schema_version:'quote-v1',privacy_policy:currentPolicy,limits:{contract_text:5000,landlord_quote:2000}}});
        if(p==='/api/negotiation/analyze-quote'){
          const json=response(req.postDataJSON());
          if(invalidReply)json.card.replies.firm.text='请核对 C-001 与 L-001。';
          return route.fulfill({json});
        }
        if(p==='/api/review/proposal'){
          const {review_context_id,clause_id,draft_request_id}=req.postDataJSON();
          if(rejectDraft)return route.fulfill({json:{status:'needs_review',review_context_id,clause_id,draft_request_id,
            reason:'参考稿未通过校验',errors:[]}});
          const question='预计何时交接？';
          return route.fulfill({json:{status:'success',review_context_id,clause_id,draft_request_id,
            proposed_message:'请核对交接安排。',evidence_ids:[],questions:[question],
            question_items:[{question_id:'q_'+'a'.repeat(32),text:question}],errors:[]}});
        }
        if(p==='/api/review/analyze-detailed'){
          reviews++;
          if(reviews>=4){
            const draft=drafts[reviews-4];
            const entries=draft.map((original_clause,i)=>({
              clause_id:'C-'+String(i+1).padStart(2,'0'),original_clause,
              risk_level:i===2?'HIGH':'LOW',explanation:'版本'+reviews+'的解读',negotiation_tip:'核对条款',evidence_ids:[]
            }));
            return route.fulfill({json:{status:'success',results:entries,total_risks:entries.length,evidence_by_id:{}}});
          }
          const items=structuredClone(results);
          items[0].explanation='版本标识'+reviews+'，测试号码13800000000，P3MASK。LAW-703规定。';
          items[0].negotiation_tip='请核对。CHAT_API_KEY=demoSecret，sk-testSecret123';
          items[0].evidence_ids=['LAW-703'];
          items[1].evidence_ids=['LAW-704','LAW-715','LAW-713'];
          items[1].explanation=exceptionLines.join('\n');
          items[4].explanation=riskSentences.join('\n');
          items[5].explanation=liabilityRisks.join('\n');
          items[7].explanation=maintenance.join('');
          items[7].evidence_ids=['LAW-713','LAW-714'];
          items[2].explanation='需要核对合同约定。'.repeat(10)+'请确认费用范围。';
          if(reviews===3)items[0].explanation='';
          const law=(article_no,law_name='中华人民共和国民法典')=>({
            law_name,article_no,verified_date:'2026-10-01',source_url:url,content:'测试原文'
          });
          items[3].explanation='仅说明不可导出';
          if(reviews===3)for(const item of items)item.risk_level='NONE';
          return route.fulfill({json:{status:'success',results:items,total_risks:items.filter(r=>r.risk_level!=='NONE').length,
            review_context_id:'privateContext',trace:[{node:'critic',status:'completed',sequence:1,attempt:1,duration_ms:1,feedback:['privateTrace']}],
            evidence_by_id:{'LAW-703':law('第七百零三条',reviews===1?'合成测试法规':'第二版测试法规'),
              'LAW-713':law('第七百一十三条'),'LAW-714':law('第七百一十四条'),'LAW-715':law(' ')}}});
        }
      }
      errors.push(req.url());
      if(u.origin!==origin)external.push(u.origin);
      return route.abort();
    });
    await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.copied=text}}}));
    await page.goto(origin,{waitUntil:'commit'});
    try{
      await page.waitForSelector('#contract-input',{state:'attached'});
      await page.evaluate(()=>{
        const el=document.querySelector('#contract-input');
        if(document.querySelector('#workspace-app[data-v-app]'))throw Error('expected unmounted template');
        el.value='甲方：张三、李四。地址：昆山市中山路8号。';
        el.dispatchEvent(new Event('input',{bubbles:true}));
      });
    }finally{releaseVue();}
    await page.waitForSelector('#workspace-app[data-v-app]');
    assert.ok(await page.locator('#boot-notice').isHidden());
    assert.equal(await page.locator('#contract-input').inputValue(),'甲方：[姓名1]、[姓名2]。地址：[详细地址]。');
    assert.equal(reviews,0);
    console.log('PASS pre-mount input and boot',zoom);
    const find=s=>page.locator(s), click=s=>find(s).click();
    const pane=async name=>{
      const tab=find('.pane-switcher [aria-controls="'+name+'"]');
      if(await tab.isVisible())await tab.click();
    };
    assert.deepEqual(await page.evaluate(()=>[innerWidth,devicePixelRatio]),[1440/zoom,zoom]);
    await pane('dossier');
    const editor=find('#contract-input'), feedback=find('.contract-actions .contract-status');
    const withPhone='房屋租赁合同，联系电话13800000000';
    async function expectFreshEditor(text){
      await editor.fill(text);
      assert.equal(await feedback.count(),0);
      await page.waitForTimeout(650);
      await editor.blur();
      assert.equal(await feedback.count(),0);
      assert.equal(await editor.inputValue(),text);
      assert.ok(await find('#input-hint').isVisible());
    }
    await find('#load-sample:enabled').waitFor();
    await editor.fill('🏠甲方：张三。合同约定如下。');
    await editor.evaluate(el=>el.setSelectionRange(5,7,'backward'));
    await page.waitForFunction(()=>document.querySelector('#contract-input').value.includes('[甲方姓名]'));
    assert.deepEqual(await editor.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection]),[5,11,'backward']);
    console.log('PASS backward masked selection',zoom);
    const notice='本机按规则遮蔽手机号、身份证号、姓名和详细地址，可能遗漏，请核对正文。';
    assert.equal(await find('#input-hint span').first().innerText(),notice);
    await editor.fill('甲方：沈星，电话：10000000001，身份证号：00000000000000000X。房屋位于北京市星纸区云墨路8号。');
    await feedback.waitFor();
    assert.match(await feedback.innerText(),/本次已遮蔽 4 处/);
    await feedback.locator('summary').click();
    assert.match(await feedback.innerText(),/姓名 1 · 身份证号 1 · 手机号码 1 · 详细地址 1/);
    assert.doesNotMatch(await feedback.innerText(),/沈星|云墨路|10000000001/);
    assert.ok(await feedback.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await editor.fill('租'.repeat(4991)+'。甲方：沈星');
    await page.waitForFunction(()=>document.querySelector('#contract-input').value.endsWith('[甲方姓名]'));
    assert.equal((await editor.inputValue()).length,5001);
    assert.ok(await find('#analyze-contract').isDisabled());
    assert.match(await feedback.innerText(),/本次已遮蔽 1 处/);
    console.log('PASS four categories, per-operation details and expanded snapshot limit',zoom);
    await editor.fill(withPhone);
    await feedback.waitFor();
    assert.equal(await editor.inputValue(),'房屋租赁合同，联系电话***');
    await expectFreshEditor('');
    await editor.fill(withPhone);
    await feedback.waitFor();
    await expectFreshEditor('另一份房屋租赁合同，双方核实费用。');
    await editor.fill(withPhone);
    await feedback.waitFor();
    await click('#load-sample');
    assert.match(await feedback.innerText(),/本次已遮蔽 11 处/);
    const sampleText=await editor.inputValue();
    assert.ok(sampleText.includes('出租人（甲方）：[甲方姓名]'));
    assert.ok(sampleText.includes('承租人（乙方）：[乙方姓名]'));
    assert.ok(sampleText.includes('北京市[详细地址]的房屋出租给乙方居住使用'));
    assert.doesNotMatch(sampleText,/沈星|林云舟|11010119880512001X|310101199908200024|13800138001|13900139002|云墨路88号/);
    await feedback.locator('summary').click();
    assert.match(await feedback.innerText(),/姓名 6 · 身份证号 2 · 手机号码 2 · 详细地址 1/);
    await editor.fill('字'.repeat(4999)+'😀');
    assert.ok(await find('#analyze-contract').isEnabled());
    const excess='字'.repeat(4999)+'😀X';
    await editor.fill(excess);
    assert.equal(await editor.inputValue(),excess);
    assert.ok(await find('#analyze-contract').isDisabled());
    await editor.fill('房屋租赁合同，双方确认交接。');
    assert.ok(await find('#analyze-contract').isEnabled());
    await editor.evaluate((el,text)=>{
      el.value=text;
      el.dispatchEvent(new Event('input',{bubbles:true}));
      document.getElementById('analyze-contract').click();
    },withPhone);
    assert.equal(await feedback.count(),1);
    assert.equal(await editor.inputValue(),'房屋租赁合同，联系电话***');
    assert.equal(reviews,0);
    await editor.evaluate((el,text)=>{
      for(const value of [text,'']){
        el.value=value;
        el.dispatchEvent(new Event('input',{bubbles:true}));
      }
    },withPhone);
    await page.waitForTimeout(650);
    assert.equal(await feedback.count(),0);
    console.log('PASS contract notice lifecycle and code-point limits',zoom);
    await find('#contract-input').fill(contract);
    async function analyze(){
      await pane('task-panel');
      await click('#mode-reactive');
      await find('#landlord-quote').fill('请核对交接材料。');
      await click('#analyze-quote');
      await find('#quote-result').waitFor();
    }
    const link='.quote-reply[data-tone="reasoned"] .reply-source';
    const source=find('#quote-result .quote-source');
    await analyze();
    assert.equal(reviews,0);
    assert.equal(await find('[data-tone="tactful"] .reply-sources').count(),0);
    assert.equal(await find(link).count(),2);
    assert.equal(await find('details.reply-sources[open]').count(),0);
    await click('details.reply-sources summary');
    assert.equal(await find('details.reply-sources button').count(),4);
    const leftState=()=>page.evaluate(()=>['contract-scroll','contract-input'].map(id=>document.getElementById(id)?.scrollTop));
    const before=await leftState();
    await find('details.reply-sources button').first().click();
    assert.equal(await source.nth(3).locator('details[open]').count(),1);
    await find(link).first().press('Enter');
    assert.equal(await source.nth(1).locator('details[open] a').getAttribute('href'),url);
    assert.ok(await source.nth(1).evaluate(el=>el===document.activeElement && el.getAnimations().length>0 &&
      Math.abs(el.getBoundingClientRect().top-el.closest('#task-panel').getBoundingClientRect().top-16)<2));
    assert.deepEqual(await leftState(),before);
    for(const tone in texts){
      await click('#copy-quote-'+tone);
      assert.equal(await page.evaluate(()=>window.copied),texts[tone]);
    }
    invalidReply=true;
    await click('#analyze-quote');
    await find('#quote-error').waitFor();
    invalidReply=false;
    await page.evaluate(()=>{navigator.clipboard.writeText=async()=>{throw Error('denied')}});
    await click('#copy-quote-firm');
    assert.equal(await find('#quote-copy-fallback').inputValue(),texts.firm);
    await pane('dossier');
    const edited=contract.replace('合同甲','合同乙');
    await find('#contract-input').fill(edited);
    await pane('task-panel');
    await find('#quote-stale').waitFor();
    await find(link).last().click();
    assert.equal(await source.first().locator('pre').innerText(),'房屋租赁合同甲');
    await pane('dossier');
    assert.equal(await find('#contract-input').inputValue(),edited);
    console.log('PASS direct quote, references, copy and stale snapshot',zoom);
    await click('#analyze-contract');
    await find('.risk-select').first().waitFor({state:'attached'});
    await pane('risk-navigation');
    assert.deepEqual(await find('.risk-heading strong').allTextContents(),topics);
    await pane('task-panel');
    await click('#mode-proactive');
    assert.ok(await find('#proposal-clause').isVisible());
    assert.ok(await find('#scenario-select').isDisabled()&&await find('#scenario-select').isHidden());
    assert.ok(await find('#proposal-goal').isDisabled()&&await find('#generate-proposal').isDisabled());
    assert.equal(await find('#proposal-budget').innerText(),'0 / 2000');
    assert.ok(await find('.draft-alternative button').isVisible());
    await pane('risk-navigation');
    assert.equal(await find('.risk-location-note').count(),1);
    await click('[data-clause="C-11"]');
    await pane('dossier');
    const missing=find('#contract-scroll #location-notice');
    await missing.waitFor({state:'visible'});
    assert.equal(await missing.innerText(),'未找到对应原句，请人工核对。');
    assert.equal(await missing.locator('button').count(),0);
    await pane('risk-navigation');
    await click('[data-clause="C-01"]');
    assert.equal(await find('#location-notice').count(),0,'Single match must omit the entire location notice');
    await pane('task-panel');
    await click('#mode-proactive');
    assert.equal(await find('.draft-alternative').count(),0);
    assert.ok(await find('.expression-styles').isVisible()&&await find('#scenario-select').isVisible());
    assert.equal(await find('#proposal-goal').getAttribute('rows'),'4');
    const direction=find('#scenario-select'),goal=find('#proposal-goal'),generate=find('#generate-proposal');
    const reason=find('#proposal-generate-readiness');
    assert.equal(await generate.getAttribute('aria-describedby'),'proposal-generate-readiness');
    assert.ok(await generate.isDisabled() && (await reason.innerText()).includes('协商目标'));
    assert.equal(await find('#proposal-budget').innerText(),'0 / 2000');
    assert.equal(await find('#proactive-panel .privacy-hint').innerText(),notice);
    await goal.fill('租'.repeat(1991)+'。甲方：沈星');
    const draftMask=find('#proactive-panel .mask-summary');
    await draftMask.waitFor();
    assert.equal((await goal.inputValue()).length,2001);
    assert.ok(await generate.isDisabled());
    await draftMask.locator('summary').click();
    assert.ok(await draftMask.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await goal.fill('');
    assert.equal(await draftMask.count(),0);
    assert.equal(await page.getByRole('combobox',{name:'沟通方向',exact:true}).getAttribute('id'),'scenario-select');
    assert.equal(await direction.getAttribute('aria-describedby'),'proposal-direction-guidance');
    assert.equal(await find('#proposal-direction-guidance').innerText(),'推荐');
    const originalHint=await goal.getAttribute('placeholder');
    await direction.selectOption('maintenance');
    assert.equal(await direction.getAttribute('aria-describedby'),null);
    assert.equal(await find('#proposal-direction-guidance').count(),0);
    assert.notEqual(await goal.getAttribute('placeholder'),originalHint);
    await goal.fill('核对交接安排');
    await generate.click();
    await find('#proposed-message').waitFor();
    assert.equal(await find('#proposal-status').count(),0);
    assert.equal(await find('.proposal-preview-link').count(),1);
    await click('.proposal-preview-link');
    assert.ok(await find('#proposal-preview').evaluate(el=>el.getBoundingClientRect().top<innerHeight));
    rejectDraft=true;
    await generate.click();
    await find('#proposal-error').waitFor();
    rejectDraft=false;
    assert.equal(await find('.proposal-preview-link').innerText(),'查看保留的草稿 ↓');
    assert.equal(await find('#proposal-preview h4').evaluate(el=>el.firstChild.textContent.trim()),'沟通草稿');
    assert.equal(await find('#proposed-message').innerText(),'请核对交接安排。');
    const answer=find('#current-answers textarea').first();
    await answer.fill('答'.repeat(1001));
    assert.ok(await generate.isDisabled());
    assert.equal((await find('#proposal-tool').innerText()).match(/超出 1 字/g)?.length,1);
    await answer.fill('');
    await goal.fill('');
    assert.ok(await generate.isDisabled());
    assert.ok((await find('.proposal-preview-link').innerText()).includes('旧稿'));
    for(const width of [1440,1280,1024,820]){
      await page.setViewportSize({width,height:900});
      await pane('task-panel');
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
      assert.deepEqual(await page.evaluate(()=>{
        const failures=[];
        const rect=s=>document.querySelector(s).getBoundingClientRect();
        for(const s of ['.draft-heading','.assistant-boundary','#proactive-panel .privacy-hint','#proposal-goal',
            '.expression-style-options','#scenario-select','#generate-proposal','#proposal-generate-readiness','#proposal-budget']){
          const el=document.querySelector(s),r=rect(s),panel=rect('#task-panel');
          if(!r.width||!r.height||r.left<panel.left-1||r.right>panel.right+1||el.scrollWidth>el.clientWidth+1||
            getComputedStyle(el).visibility==='hidden') failures.push(s);
        }
        const action=rect('#generate-proposal'),info=rect('#proposal-generate-readiness');
        if(info.top<action.bottom-1||info.top-action.bottom>24)failures.push('reason gap');
        if(rect('.draft-heading').bottom>rect('#proactive-panel .tool-context').top)failures.push('header overlap');
        if(document.documentElement.scrollWidth>innerWidth+1)failures.push('page overflow');
        return failures;
      }),[],String({width,zoom}));
    }
    await page.setViewportSize({width:1440,height:900});
    await pane('risk-navigation');
    console.log('PASS draft privacy, recommendation, budget, one success link and responsive layout',zoom);
    const tally=()=>find('#review-tally span').allTextContents();
    const mark=async (id,value)=>{
      await pane('risk-navigation');
      await click('[data-clause="'+id+'"]');
      await pane('task-panel');
      await find('#review-mark').selectOption(value);
      await pane('risk-navigation');
      assert.equal(await find('[data-clause="'+id+'"] .review-mark').innerText(),value);
    };
    const preview=async()=>{
      await pane('risk-navigation');
      await click('#open-checklist');
      await find('#review-checklist[open]').waitFor();
      assert.ok(await find('#review-checklist').evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
        el.scrollHeight<=el.clientHeight+1 && el.getBoundingClientRect().bottom<=innerHeight));
      return find('#checklist-text').inputValue();
    };
    const closePreview=async()=>{
      await page.keyboard.press('Escape');
      await find('#checklist-text').waitFor({state:'detached'});
    };
    assert.deepEqual(await tally(),['待处理 9']);
    assert.equal(await find('#open-comparison').count(),0);
    assert.equal(await find('[data-clause="C-04"] .review-mark').count(),0);
    const explanation=find('#clause-explanation');
    const readClause=async id=>{
      await pane('risk-navigation');
      await click('[data-clause="'+id+'"]');
      await pane('task-panel');
      return explanation.locator('p').allTextContents();
    };
    assert.deepEqual(await readClause('C-02'),exceptionLines);
    const laws=find('#quote-clause-context .law-evidence');
    assert.deepEqual(await laws.locator('summary').allTextContents(),['《民法典》第七百一十三条 · 法条全文']);
    // LAW-704 is absent, LAW-715 has a blank article number.
    assert.deepEqual(await laws.locator('[data-evidence-state="unavailable"] strong').allTextContents(),
      ['引用内容暂无法展示','引用内容暂无法展示']);
    assert.doesNotMatch(await laws.textContent(),/LAW-/);
    assert.equal(await explanation.locator('strong,em').count(),0);
    assert.deepEqual(await readClause('C-06'),liabilityRisks);
    assert.deepEqual(await explanation.locator('strong').allTextContents(),liabilityRisks.map(s=>s.slice(0,-1)));
    assert.deepEqual(await readClause('C-05'),riskSentences);
    assert.deepEqual(await explanation.locator('strong').allTextContents(),riskSentences.map(s=>s.split('，')[0]));
    assert.equal(await explanation.locator('h3,h4').count(),0);
    const sourceStyle=selector=>find('#submitted-document '+selector).first().evaluate(el=>{
      const style=getComputedStyle(el);return [style.backgroundColor,style.boxShadow];
    });
    const selectedHigh=await sourceStyle('mark.current');
    assert.notEqual(selectedHigh[1],'none');
    assert.equal((await sourceStyle('mark.source-high:not(.current)'))[0],'rgb(250, 229, 230)');
    assert.equal((await sourceStyle('mark[data-clauses~="C-02"]'))[0],'rgb(248, 237, 206)');
    assert.equal((await sourceStyle('mark.source-neutral'))[0],'rgba(0, 0, 0, 0)');
    const long=await readClause('C-03');
    assert.notEqual((await sourceStyle('mark.current'))[1],'none');
    assert.equal((await sourceStyle('mark[data-clauses~="C-05"]'))[0],'rgb(250, 229, 230)');
    console.log('PASS conservative risk emphasis, exceptions and inactive source contrast',zoom);
    assert.ok(long.length>1);
    assert.equal(long.join(''),'需要核对合同约定。'.repeat(10)+'请确认费用范围。');
    await pane('risk-navigation');
    await click('[data-risk-filter="ALL"]');
    assert.deepEqual(await readClause('C-08'),[
      maintenance[0].replace('LAW-713','《民法典》第七百一十三条'),
      maintenance[1].replace('LAW-714','《民法典》第七百一十四条'),maintenance[2]
    ]);
    assert.deepEqual(await explanation.locator('strong').allTextContents(),[maintenance[2].split('，')[0]]);
    assert.ok(await explanation.evaluate(el=>el.clientWidth>0&&[el,el.parentElement,document.documentElement]
      .every(node=>node.scrollWidth<=node.clientWidth+1)));
    assert.deepEqual(await readClause('C-04'),['仅说明不可导出']);
    console.log('PASS verified references, C-08 paragraphs, emphasis, exceptions, escaping and width',zoom);
    await mark('C-01','待协商');
    await mark('C-02','已核对');
    await mark('C-03','接受风险');
    const counts=['待处理 6','待协商 1','已核对 1','接受风险 1'];
    assert.deepEqual(await tally(),counts);
    for(const [width,height] of zoom===2?[[1440,900]]:[[1440,900],[1366,768],[1280,720],[1213,720],[1212,720],[1152,720],[1024,650],[820,650]]){
      await page.setViewportSize({width,height});
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
      const m=await page.evaluate(()=>{
        const nav=document.querySelector('#risk-navigation'),list=document.querySelector('#risk-items');
        const cards=[...list.querySelectorAll('button')];
        if(nav.scrollWidth>nav.clientWidth+1||nav.scrollHeight>nav.clientHeight+1)
          throw Error('review header overflow');
        const work=document.querySelector('#workspace'),doc=document.querySelector('#dossier'),task=document.querySelector('#task-panel');
        const aligned=[doc,task].every(el=>Math.abs(el.getBoundingClientRect().top-nav.getBoundingClientRect().top)<1);
        if([work,doc,task].some(el=>el.scrollWidth>el.clientWidth+1))throw Error('workspace overflow');
        return {workspace:work.clientWidth,aligned,doc:doc.offsetWidth,task:task.offsetWidth,
          nav:nav.offsetWidth,height:nav.offsetHeight,card:cards[0].offsetWidth,listHeight:list.clientHeight,
          maxCardHeight:Math.max(...cards.map(c=>c.offsetHeight)),
          clipped:cards.filter(c=>c.scrollWidth>c.clientWidth+1||c.scrollHeight>c.clientHeight+1||
            c.offsetHeight>list.clientHeight+1||c.querySelector('button,a,input,select')||
            c.lastElementChild.getBoundingClientRect().bottom>c.getBoundingClientRect().bottom+1).map(c=>c.dataset.clause)};
      });
      console.log(width,height,zoom,m);
      assert.deepEqual(m.clipped,[]);
      if(zoom===1&&width<=1152)assert.deepEqual([m.height,m.card],[136,210]);
      if(zoom===1&&width>=1213){
        assert.equal(m.nav,236);assert.ok(m.aligned);
        assert.ok(m.task>=400&&m.task<=440);
      }
      if(zoom===1&&width===1280)assert.ok(m.task<425&&m.doc>550);
      if(zoom===1&&width===1440)assert.equal(m.task,440);
      if(zoom===1&&width===1213)assert.equal(m.workspace,1181);
      if(zoom===1&&width===1212)assert.deepEqual([m.workspace,m.height,m.card],[1180,136,210]);
    }
    await click('[data-risk-filter="HIGH"]');
    assert.equal(await find('.risk-select').count(),3);
    assert.deepEqual(await tally(),counts);
    const report=await preview();
    assert.match(report,/第 1 次分析/);
    assert.match(report,/P3MASK。《合成测试法规》第七百零三条规定。/);
    assert.ok(report.includes('LAW-704、LAW-703、LAW-715、LAW-999'));
    assert.ok(report.includes('\\<em\\>原文 & 示例\\</em\\>'));
    assert.equal((report.match(/^### /gm)||[]).length,9);
    const [pending,handled]=report.split('## 已核对与接受风险');
    assert.match(pending,/C-01 .*待协商/);
    assert.match(handled,/C-02 .*已核对/);
    assert.match(handled,/C-03 .*接受风险/);
    for(const expected of ['合同摘录','风险说明','协商建议','合成测试法规 第七百零三条','2026-10-01',url,'核验信息暂不可用','未引用具体法条','姓名','详细地址','P3MASK'])
      assert.ok(report.includes(expected),expected);
    assert.doesNotMatch(report,/13800000000|demoSecret|testSecret|API_KEY|privateContext|privateTrace|review_context_id|请核对交接材料|仅说明不可导出|模拟练习|C-04|C-08/);
    // Refresh the test policy after preview to prove the second scan runs before writeText.
    currentPolicy={...policy,phone_pattern:policy.phone_pattern+'|P3MASK',version:'p3-test'};
    const refreshed=page.waitForResponse(r=>r.url().endsWith('/quote-meta'));
    await find('.startup-refresh').evaluate(el=>el.click());
    await (await refreshed).finished();
    await page.evaluate(()=>{window.copied=null;navigator.clipboard.writeText=async text=>{window.copied=text}});
    await click('#copy-checklist');
    assert.equal(await page.evaluate(()=>window.copied),null);
    const rescanned=await find('#checklist-text').inputValue();
    assert.equal(rescanned,report.replace('P3MASK','***'));
    await click('#copy-checklist');
    assert.equal(await page.evaluate(()=>window.copied),rescanned);
    await page.evaluate(()=>{navigator.clipboard.writeText=async()=>{throw Error('denied')}});
    await click('#copy-checklist');
    await find('#review-checklist-status').getByText(/手动复制/).waitFor();
    assert.equal(await find('#checklist-text').evaluate(el=>el.value.slice(el.selectionStart,el.selectionEnd)),rescanned);
    await closePreview();
    console.log('PASS grouped checklist, privacy recheck and clipboard fallback',zoom);
    await click('[data-risk-filter="ALL"]');
    await find('[data-clause="C-03"]').focus();
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.clause),'C-04');
    await page.keyboard.press('Enter');
    assert.equal(await find('#review-mark').count(),0);
    await find('#contract-scroll').getByText(/原句位置\s*1\s*\/\s*2/).waitFor();
    await page.getByText('下一处',{exact:true}).click();
    await find('#contract-scroll').getByText(/原句位置\s*2\s*\/\s*2/).waitFor();
    console.log('PASS layout, keyboard, filter, repeated text',zoom);
    await analyze();
    await find(link).last().click();
    assert.equal(await source.first().locator('pre').innerText(),'房屋租赁合同乙');
    await pane('dossier');
    await click('#edit-contract');
    await find('#contract-input').fill(contract.replace('合同甲','合同丙'));
    await click('#analyze-contract');
    const versions=find('select[aria-label="查看分析版本"]');
    await versions.locator('option').nth(1).waitFor({state:'attached'});
    assert.deepEqual(await tally(),['待处理 9']);
    await mark('C-01','接受风险');
    const newer=await preview();
    assert.match(newer,/第 2 次分析/);
    assert.match(newer,/C-01 .*接受风险/);
    assert.match(newer,/版本标识2/);
    assert.ok(newer.includes('《第二版测试法规》第七百零三条规定。'));
    assert.doesNotMatch(newer,/版本标识1/);
    await page.evaluate(()=>{navigator.clipboard.writeText=()=>new Promise((_,reject)=>{window.lateReject=reject})});
    await click('#copy-checklist');
    await closePreview();
    await preview();
    await page.evaluate(()=>window.lateReject(Error('late')));
    assert.equal(await find('#review-checklist-status').innerText(),'');
    await page.evaluate(()=>{navigator.clipboard.writeText=()=>new Promise(resolve=>{window.lateResolve=resolve})});
    await click('#copy-checklist');
    await closePreview();
    await preview();
    await page.evaluate(()=>window.lateResolve());
    assert.equal(await find('#review-checklist-status').innerText(),'');
    assert.ok(await find('#copy-checklist').isEnabled());
    assert.equal(await find('#checklist-text').inputValue(),newer);
    await closePreview();
    await analyze();
    assert.equal(await find('.quote-source details[open]').count(),0);
    await find(link).last().click();
    assert.equal(await source.first().locator('pre').innerText(),'房屋租赁合同丙');
    await pane('dossier');
    await versions.selectOption({index:0});
    assert.deepEqual(await tally(),counts);
    const old=await preview();
    assert.match(old,/第 1 次分析/);
    assert.match(old,/C-01 .*待协商/);
    assert.match(old,/版本标识1/);
    assert.ok(old.includes('《合成测试法规》第七百零三条规定。'));
    assert.doesNotMatch(old,/版本标识2/);
    // A synthetic version change behind the modal must not redirect a pending export.
    await versions.evaluate(el=>{el.selectedIndex=1;el.dispatchEvent(new Event('change'))});
    await page.evaluate(()=>{window.copied=null;navigator.clipboard.writeText=async text=>{window.copied=text}});
    await click('#copy-checklist');
    assert.equal(await page.evaluate(()=>window.copied),old);
    await closePreview();
    await pane('dossier');
    await versions.selectOption({index:0});
    await pane('task-panel');
    await click('#mode-reactive');
    await find(link).last().click();
    assert.equal(await source.first().locator('pre').innerText(),'房屋租赁合同乙');
    await pane('dossier');
    await click('#edit-contract');
    await find('#contract-input').fill(contract.replace('合同甲','合同丁'));
    await click('#analyze-contract');
    await versions.locator('option').nth(2).waitFor({state:'attached'});
    assert.equal(await find('.review-mark').count(),0);
    assert.deepEqual(await readClause('C-01'),[]);
    const empty=await preview();
    assert.match(empty,/本次未标出风险/);
    assert.doesNotMatch(empty,/合同摘录|版本标识|C-01/);
    await closePreview();
    async function addDraft(index){
      await pane('dossier');
      await click('#edit-contract');
      const extra=index===3?repeated+'\n'+'附件内容。'.repeat(100):index===0?'钥匙须返还。':index===1?'清点 家具。':'';
      await find('#contract-input').fill(['房屋租赁合同 '+(index+1),...drafts[index],extra].join('\n'));
      await click('#analyze-contract');
      await versions.locator('option').nth(3+index).waitFor({state:'attached'});
    }
    await addDraft(0);
    await pane('risk-navigation');
    assert.equal(await find('[data-clause="C-02"] .risk-heading strong').innerText(),'转租约定');
    const permitted=await preview();
    assert.match(permitted,/### C-02 · 转租约定[^\n]*\n\n- 合同摘录：可以转租。/);
    await closePreview();
    await mark('C-01','已核对');
    await addDraft(1);
    assert.deepEqual(await tally(),['待处理 11']);
    const originalVersion=await versions.inputValue();
    const rows=find('.compare-row'), pick=i=>rows.nth(i).locator('.compare-pick');
    const dialog=find('#version-compare');
    // Dispatch directly to exercise the handlers even when the modal makes the background inert.
    async function checkReentry(trigger,modal){
      const {calls,received}=await page.evaluate(async ({trigger,modal})=>{
        const button=document.querySelector(trigger), dialog=document.querySelector(modal);
        const original=dialog.showModal;
        let calls=0,received=0;
        const countClick=()=>{received++};
        button.addEventListener('click',countClick);
        dialog.showModal=function(){calls++;return original.call(this)};
        try{
          for(let i=0;i<2;i++)button.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true}));
          await window.Vue.nextTick();
        }finally{
          button.removeEventListener('click',countClick);
          delete dialog.showModal;
        }
        return {calls,received};
      },{trigger,modal});
      assert.equal(received,2);
      assert.equal(calls,0);
    }
    const openCompare=async()=>{
      await pane('dossier');
      await click('#open-comparison');
      await find('#version-compare[open]').waitFor();
    };
    const closeCompare=async()=>{
      await page.keyboard.press('Escape');
      await find('#compare-before').waitFor({state:'detached'});
    };
    await openCompare();
    assert.equal(await find('#compare-before').inputValue(),'3');
    assert.equal(await find('#compare-after').inputValue(),'4');
    assert.equal(await rows.count(),0);
    await click('#compare-confirm');
    assert.equal(await rows.count(),11);
    assert.match(await find('.compare-summary').innerText(),/原句一致 1 · 仅排版差异 1 · 人工配对 0 · 待人工对照 9 · 新版未配对 9/);
    assert.match(await find('.compare-version .compare-note').first().innerText(),/高风险 1 · 中风险 0 · 低风险 10/);
    assert.equal(await find('#compare-unpaired .compare-entry').count(),9);
    assert.equal(await pick(2).inputValue(),'3');
    assert.equal(await rows.nth(2).getAttribute('data-match'),'仅排版差异');
    assert.equal(await pick(3).inputValue(),'2');
    assert.equal(await rows.nth(3).getAttribute('data-match'),'原句一致');
    assert.match(await rows.nth(3).innerText(),/风险等级变化/);
    for(const i of [0,1,4,5,6,7,8,9,10]){
      assert.equal(await pick(i).inputValue(),'');
      assert.equal(await rows.nth(i).getAttribute('data-match'),'待人工对照');
    }
    assert.match(await rows.nth(4).innerText(),/重复/);
    assert.match(await rows.nth(10).innerText(),/重复/);
    assert.match(await rows.nth(5).innerText(),/遮蔽/);
    assert.match(await rows.nth(8).innerText(),/未检出/);
    assert.doesNotMatch(await dialog.innerText(),/已解决的风险|判定已解决|风险消除率/);
    await pick(0).selectOption('0');
    assert.equal(await rows.nth(0).getAttribute('data-match'),'人工配对');
    await checkReentry('#open-comparison','#version-compare');
    assert.equal(await pick(0).inputValue(),'0');
    assert.equal(await find('#compare-confirm').isChecked(),true);
    assert.deepEqual(await rows.nth(0).locator('mark').allTextContents(),['2','3']);
    assert.ok(await pick(1).locator('option[value="0"]').isDisabled());
    await pick(1).selectOption('1');
    assert.equal(await rows.nth(1).locator('mark').innerText(),'不');
    await pick(0).selectOption('');
    assert.ok(await pick(1).locator('option[value="0"]').isEnabled());
    assert.equal(await find('#compare-unpaired .compare-entry').count(),8);
    assert.ok(await dialog.evaluate(el=>[el,el.querySelector('.compare-body'),...el.querySelectorAll('.compare-row')].every(
      n=>n.scrollWidth<=n.clientWidth+1)&&el.getBoundingClientRect().bottom<=innerHeight));
    if(zoom===2){
      await page.setViewportSize({width:1280,height:720});
      assert.equal(await page.evaluate(()=>innerWidth),640);
      assert.ok(await dialog.evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight&&
        el.querySelector('.compare-body').scrollWidth<=el.querySelector('.compare-body').clientWidth+1));
      await page.setViewportSize({width:1440,height:900});
    }
    await pick(3).selectOption('');
    assert.ok(await pick(0).locator('option[value="2"]').isEnabled());
    await find('#compare-before').selectOption('4');
    assert.equal(await find('#compare-confirm').count(),0);
    assert.equal(await rows.count(),0);
    await find('#compare-before').selectOption('3');
    assert.equal(await find('#compare-confirm').isChecked(),false);
    await click('#compare-confirm');
    assert.equal(await pick(1).inputValue(),'');
    assert.equal(await pick(3).inputValue(),'2');
    await pick(0).selectOption('0');
    await closeCompare();
    assert.equal(await versions.inputValue(),originalVersion);
    await preview();
    await page.evaluate(()=>{navigator.clipboard.writeText=async()=>{}});
    await click('#copy-checklist');
    await find('#review-checklist-status').getByText('清单已复制。').waitFor();
    await checkReentry('#open-checklist','#review-checklist');
    assert.equal(await find('#review-checklist-status').innerText(),'清单已复制。');
    await closePreview();
    console.log('PASS permitted subletting, late copy success and modal reentry',zoom);
    assert.deepEqual(await tally(),['待处理 11']);
    await openCompare();
    assert.equal(await rows.count(),0);
    await click('#compare-confirm');
    assert.equal(await pick(0).inputValue(),'');
    await pick(0).selectOption('0');
    await click('#compare-confirm');
    assert.equal(await rows.count(),0);
    await click('#compare-confirm');
    assert.equal(await pick(0).inputValue(),'');
    await closeCompare();
    await addDraft(2);
    await openCompare();
    await find('.compare-version summary').last().click();
    assert.match(await find('.compare-preview').last().innerText(),/另一个出租人/);
    assert.equal(await rows.count(),0);
    assert.equal(await find('#compare-confirm').isChecked(),false);
    // Even with mistaken confirmation, matching IDs must not pair unrelated clauses.
    await click('#compare-confirm');
    assert.equal(await find('.compare-row[data-match="待人工对照"]').count(),11);
    assert.equal(await find('#compare-unpaired .compare-entry').count(),2);
    await closeCompare();
    await versions.selectOption({index:3});
    assert.deepEqual(await tally(),['待处理 10','已核对 1']);
    await versions.selectOption({index:0});
    await openCompare();
    assert.equal(await find('#compare-before').inputValue(),'0');
    assert.equal(await find('#compare-after').inputValue(),'1');
    await click('#compare-confirm');
    const pair=rows.first().locator('.compare-entry');
    const notes=await pair.locator('.compare-note').allTextContents();
    assert.match(notes[0],/《合成测试法规》第七百零三条规定。/);
    assert.match(notes[1],/《第二版测试法规》第七百零三条规定。/);
    assert.deepEqual(await pair.evaluateAll(entries=>entries.map(e=>e.querySelector('p').textContent)),[clauses[0],clauses[0]]);
    await pick(0).selectOption('');
    assert.match(await find('#compare-unpaired').innerText(),/《第二版测试法规》第七百零三条规定。/);
    await closeCompare();
    assert.deepEqual(await tally(),counts);
    assert.equal(reviews,6);
    console.log('PASS comparison, duplicate and changed text, manual pairing, separate contracts and marks',zoom);
    await page.setViewportSize({width:1440,height:900});
    await addDraft(3);
    const feesReport=await preview();
    assert.match(feesReport,/### C-05 · 水电计价 · 低风险/);
    assert.match(feesReport,/### C-06 · 固定保洁费 · 低风险/);
    await closePreview();
    await pane('dossier');
    await click('#edit-contract');
    await editor.fill('不同于已提交版本的租赁合同编辑稿。');
    await page.getByText('查看分析原文',{exact:true}).click();
    await find('#contract-scroll .notice-warn').waitFor();
    const choose=async id=>{await pane('risk-navigation');await click('[data-clause="'+id+'"]');};
    const bounds=async(expected,tall=false)=>{
      await page.waitForFunction(({expected,tall})=>{
        const host=document.querySelector('#contract-scroll');
        const marks=[...host.querySelectorAll('mark.current')];
        if(!host.clientHeight||marks.map(m=>m.textContent).join('')!==expected)return false;
        const rects=marks.map(m=>m.getBoundingClientRect());
        const start=host.getBoundingClientRect().top+host.clientTop;
        const top=Math.min(...rects.map(r=>r.top))-start;
        const bottom=Math.max(...rects.map(r=>r.bottom))-start;
        return tall ? bottom-top>host.clientHeight&&Math.abs(top-12)<=1 :
          top>=10&&bottom<=host.clientHeight-10;
      },{expected,tall});
      return find('mark.current').first().evaluate(m=>Number(m.dataset.start));
    };
    await choose('C-02');
    await bounds(oversized,true);
    if(zoom===2)assert.equal(await find('.pane-switcher [aria-controls="task-panel"]').innerText(),'解读与沟通');
    await choose('C-03');
    await bounds(splitClause);
    assert.ok(await find('mark.current').count()>=3);
    assert.ok(await find('mark.current[data-clauses~="C-04"]').count());
    // Only the first line intersects. Selecting it again must reveal all fragments.
    const clipped=await find('#contract-scroll').evaluate(host=>{
      const marks=host.querySelectorAll('mark.current');
      const edge=host.getBoundingClientRect().top+host.clientTop+host.clientHeight;
      host.scrollTop+=marks[0].getBoundingClientRect().top-edge+24;
      return marks[0].getBoundingClientRect().top<edge-12&&marks[marks.length-1].getBoundingClientRect().bottom>edge;
    });
    assert.ok(clipped,'partial intersection fixture');
    await choose('C-03');
    await bounds(splitClause);
    await choose('C-01');
    const firstStart=await bounds(repeated);
    await page.getByText('下一处',{exact:true}).click();
    await find('#contract-scroll').getByText(/原句位置\s*2\s*\/\s*2/).waitFor();
    assert.ok(await bounds(repeated)>firstStart);
    await page.getByText('上一处',{exact:true}).click();
    assert.equal(await bounds(repeated),firstStart);
    console.log('PASS full geometry, tall first line, split overlap, repeated occurrences and version warning',zoom);
    assert.deepEqual(errors,[]);
    assert.deepEqual(external,[]);
    console.log('PASS external_requests=0',zoom);
    console.log('PASS version isolation',zoom);
  } finally {
    if(context)await context.close();
    if(path.dirname(fs.realpathSync(profile))===fs.realpathSync(base) && path.basename(profile).startsWith('cards-edge-'))
      fs.rmSync(profile,{recursive:true,maxRetries:5,retryDelay:300});
  }
}
check(1).then(()=>check(2)).catch(e=>{console.error(e);process.exitCode=1});
