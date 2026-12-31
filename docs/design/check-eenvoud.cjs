// Run on demand after installing the frontend dependencies and Playwright Chromium.
// Pass a new .html file path to export and test a standalone copy.
const {chromium} = require('../../ems/web/frontend/node_modules/playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {pathToFileURL} = require('node:url');
const source = path.join(__dirname, 'ems-eenvoud.html');
let file = source;
if (process.argv[2]) {
  const assets = {};
  for (const name of ['day','night','dusk','house-4-day','house-4-dusk','house-4-night','auto-2']) {
    const asset = path.resolve(__dirname, '../../ems/web/frontend/src/assets/home', name+'.webp');
    assets[name] = 'data:image/webp;base64,'+fs.readFileSync(asset).toString('base64');
  }
  file = path.resolve(process.argv[2]);
  assert(file.endsWith('.html'));
  const output = fs.readFileSync(source,'utf8').replace("const imagePath=name=>base+name+'.webp';",
    'const images='+JSON.stringify(assets)+';const imagePath=name=>images[name];');
  fs.writeFileSync(file,output,{flag:'wx'});
}
async function run(browser) {
  const p = await browser.newPage({viewport:{width:1280,height:940},reducedMotion:'reduce'});
  const errors = [];
  p.on('pageerror',err=>errors.push(err.message));
  await p.route(/^https?:/,route=>{errors.push('External request');return route.abort()});
  await p.goto(pathToFileURL(file).href);
  assert.deepEqual(errors,[]);
  const click = a=>p.locator('[data-action="'+a+'"]').first().click({timeout:2200});
  const select = (id,index)=>p.selectOption('#'+id,{index},{timeout:2000});
  const text = ()=>p.locator('main').innerText();
  const shot = async name=> {
    await p.evaluate(()=>Promise.all([...document.images].map(img=>img.decode())));
    if (process.env.EMS_DESIGN_SHOTS) await p.screenshot({path:path.join(process.env.EMS_DESIGN_SHOTS,name+'.png'),fullPage:true});
  };
  await shot('home');
  const results=await p.evaluate(async()=>{
    const pick=(id,i)=>{
      const element=document.getElementById(id);
      element.selectedIndex=i;
      element.dispatchEvent(new Event('change'));
    };
    const tap=a=>document.querySelector('[data-action="'+a+'"]').click();
    const failures=new Set();
    let count=0;
    for(let lang=0;lang<2;lang++){
      for(let d=0;d<10;d++){
        pick('device',d);
        for(let s=0;s<7;s++){
          pick('scenario',s);
          for(let screen=s===6?-1:0;screen<5;screen++){
            if(screen>=0)tap('go'+screen);
            const name=[lang,d,s,screen].join('/');
            await Promise.all([...document.images].map(img=>img.decode()));
            for(const el of document.querySelectorAll('main,nav,article,.frame,button,.tabs,.times,.row,summary')){
              if(el.scrollWidth>el.clientWidth+1)failures.add(name+' '+el.tagName+' '+el.innerText.slice(0,20));
            }
            if(document.querySelectorAll('nav button').length!==5)failures.add('nav '+name);
            count++;
          }
        }
      }
      document.querySelector('#lang').click();
    }
    return {count,failures:[...failures]};
  });
  console.log(results.count,'screens, overflow:',results.failures.length,results.failures.slice(0,6));
  await select('device',1);await select('scenario',1);await shot('risk');
  await click('go2');await click('early');await shot('early');
  assert.match(await text(),/56%/);
  assert.match(await text(),/07:00/);
  await select('device',7);assert.match(await text(),/06:00/);
  await shot('book');await click('early');assert.match(await text(),/68%/);
  await click('schedule');await click('pick1');await select('device',8);
  assert.equal(await p.locator('[data-action=pick1]').getAttribute('aria-pressed'),'true');
  await click('cancel');assert.match(await text(),/07:00/);
  await click('schedule');await click('pick1');await click('save');
  await click('go0');assert.match(await text(),/08:00/);assert.doesNotMatch(await text(),/68%/);
  await p.locator('.chart circle').nth(2).click({timeout:2000});
  assert.equal(await p.locator('[data-action=time2]').getAttribute('aria-pressed'),'true');
  await click('go1');await p.locator('summary').click();
  await select('device',5);assert.match(await text(),/20:00/);assert.equal(await p.locator('details[open]').count(),1);
  await shot('plan');await click('time0');assert.match(await text(),/Nu gemeten/i);
  await select('scenario',2);await click('go2');assert.doesNotMatch(await text(),/%/);
  await select('scenario',3);assert.equal(await p.locator('article [data-action=go2]').count(),0);
  await select('scenario',4);await click('schedule');assert.equal(await p.locator('[data-action=save]').count(),0);
  await select('scenario',5);await click('advice');await click('pick1');await click('save');
  assert.match(await text(),/80%/);
  await click('trial');assert.match(await text(),/3,42/);await shot('trial');
  await click('bell');await click('expire');assert.match(await text(),/voorbij/);
  await click('back');assert.match(await text(),/3,42/);
  await p.setViewportSize({width:320,height:650});await select('device',0);
  await select('scenario',0);await shot('small');
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=320));
  assert.equal(results.failures.length,0);
  assert.deepEqual(errors,[]);
  console.log('Interaction checks passed');
}
(async()=>{
  const browser=await chromium.launch();
  try{await run(browser)}finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
