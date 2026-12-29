/* Run on the local HTML just produced by course_map.py. */
const { chromium } = require('playwright');
const fs = require('node:fs'), assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url'), path = require('node:path');

async function run() {
  const [, , html, screenshot] = process.argv;
  if (!html) throw Error('node verify.cjs MAP.html [PREVIEW.png]');
  const exe = [process.env.CHROME_PATH, chromium.executablePath(),
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/usr/bin/chromium','/usr/bin/google-chrome'].find(p=>p && fs.existsSync(p));
  const browser = await chromium.launch({headless:true, executablePath:exe});
  try {
    const t = await browser.newPage({viewport:{width:1440,height:830},offline:true});
    const errors = [];
    t.on('pageerror', err=>errors.push(err.message));
    t.on('request', r=>{if (/^https?:/.test(r.url())) errors.push('外链 '+r.url())});
    await t.goto(pathToFileURL(path.resolve(html)).href,{timeout:90000});
    if (screenshot) await t.screenshot({path:screenshot});
    const results = await t.evaluate(()=>{
      const issues = [], seen = new Set();
      let topics=0, homework=0, branches=0;
      function layout(initial){
        const labels=[...map.querySelectorAll('text')].map(e=>[e.textContent,e.getBoundingClientRect()]);
        for(let i=0; i<labels.length; i++){
          const [name,a]=labels[i];
          if(initial && (a.left<0 || a.right>innerWidth || a.top<32 || a.bottom>innerHeight)) issues.push([chapter,'初始越界',name]);
          for(let j=i+1;j<labels.length;j++){
            const [other,b]=labels[j];
            if(Math.min(a.right,b.right)-Math.max(a.left,b.left)>1 && Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1)
              issues.push([chapter,'文字重叠',name,other]);
          }
        }
      }
      for(const k of Object.keys(chapters)){
        picker.value=k;choose();layout(true);
        const all=[];
        function collect(n){all.push(n);if(n.children){n.open=true;n.children.forEach(collect)}}
        trees.flat().forEach(collect);draw();layout(false);
        for(const n of all){
          if(!n.page){branches++;continue}
          n.g.dispatchEvent(new MouseEvent('click',{bubbles:true}));
          const doc=n.hw?'H'+n.hw.split('.')[0]:k, slide=document.getElementById('p'+doc+'_'+n.page);
          if(!modal.open||page!==n.page||docId!==doc||!slide||img.getAttribute('src')!=='data:image/webp;base64,'+slide.textContent)
            issues.push([k,'入口错误',n.name]);
          modal.close();
          n.hw?homework++:topics++;
        }
        for(const p of chapters[k].order)seen.add('p'+k+'_'+p)
      }
      for(const [key,n] of Object.entries(hwCounts))for(let p=1;p<=n;p++)seen.add('p'+key+'_'+p);
      const assets=document.querySelectorAll('script[type="application/octet-stream"]');
      for(const e of assets)if(!seen.delete(e.id)||!e.textContent.startsWith('UklGR')||e.textContent.length<100)issues.push(['原页异常',e.id]);
      if(seen.size)issues.push(['缺少资源',...seen]);
      picker.selectedIndex=0;choose();
      return {chapters:picker.length,topics,homework,branches,pages:assets.length,issues};
    });
    console.log(JSON.stringify(results));
    assert.deepEqual(results.issues,[]);
    assert(results.topics>0);
    t.setDefaultTimeout(8000);
    const mouse=t.mouse;
    await mouse.move(720,415);await mouse.wheel(0,-120);await t.waitForFunction(()=>scale>1);
    const anchor=await t.evaluate(()=>{
      const n=trees.flat().find(a=>a.children);
      if(!n)return true;
      const pos=()=>{const r=n.g.querySelector('circle').getBoundingClientRect();return [r.x,r.y,r.width,scale]};
      const a=pos();n.g.dispatchEvent(new MouseEvent('click',{bubbles:true}));
      const b=pos();return a.every((v,i)=>Math.abs(v-b[i])<0.1)
    });
    assert(anchor,'展开后节点位置或缩放发生改变');
    const open=()=>t.evaluate(()=>{
      const k=Object.keys(chapters).find(k=>chapters[k].order.length>1)||picker.options[0].value;
      picker.value=k;choose();
      const target=chapters[k].order[0];
      let node;
      function expand(n){if(n.children){n.open=true;n.children.forEach(expand)}else if(!n.hw && n.page===target)node=n}
      trees.flat().forEach(expand);draw();
      const transform=map.getAttribute('transform');
      node.g.dispatchEvent(new MouseEvent('click',{bubbles:true}));
      return {transform,next:chapters[k].order[1],first:target}
    });
    const base=await open();
    await t.waitForFunction(()=>modal.open&&img.complete&&img.naturalWidth>0);
    await mouse.move(780,380);
    if(base.next){
      await mouse.wheel(0,120);await t.waitForFunction(n=>page===n,base.next);
      await mouse.wheel(0,-120);await t.waitForFunction(n=>page===n,base.first);
      assert.equal(await t.evaluate(()=>zoom),1);
    }
    await t.keyboard.down('Control');await mouse.wheel(0,-240);
    await t.waitForFunction(()=>zoom>1.1);await t.keyboard.up('Control');
    assert.equal(await t.evaluate(()=>page),base.first);
    const x=await t.evaluate(()=>dx);
    await mouse.down();await mouse.move(860,420,{steps:5});await mouse.up();
    assert(await t.evaluate(x=>modal.open&&Math.abs(dx-x-80)<1,x),'拖动误退出或没有移动');
    await mouse.down();await mouse.move(805,380);await mouse.move(860,420);await mouse.up();
    assert(await t.evaluate(()=>modal.open),'拖回起点后误退出');
    await mouse.click(780,380);
    assert(await t.evaluate(tf=>!modal.open&&map.getAttribute('transform')===tf,base.transform),'单击返回改变导图');
    await open();await t.keyboard.press('Escape');
    assert(await t.evaluate(()=>!modal.open),'Esc 返回失败');
    assert.deepEqual(errors,[]);
    console.log('离线打开、入口、布局、缩放、翻页、拖动与返回检查通过');
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1});
