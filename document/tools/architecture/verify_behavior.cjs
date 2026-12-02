// Execute the delivered behavior module with the DOM boundary it uses. No browser automation.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const html=fs.readFileSync(process.argv[2]||path.join(__dirname,'../../Architecture.html'),'utf8');
const data=JSON.parse(html.match(/<script id="behavior-data" type="application\/json">(.*?)<\/script>/s)[1]);
const listeners={},observers=[];let focused=null,serial=0;
class Element {
 constructor(tag='div'){Object.assign(this,{tag,children:[],dataset:{},attrs:{},events:{},style:{setProperty(k,v){this[k]=v;},removeProperty(k){delete this[k];}},hidden:false,checked:false,value:'',textContent:'',offsetHeight:48,offsetWidth:600,clientWidth:600,clientHeight:400,scrollTop:0,scrollLeft:0});}
 addEventListener(name,fn){(this.events[name]??=[]).push(fn);}
 fire(type,props={}){for(const fn of this.events[type]||[])fn({type,target:this,preventDefault(){},...props});}
 click(){this.fire('click');}
 append(...children){this.children.push(...children);for(const c of children)if(typeof c==='object')c.parent=this;}
 replaceChildren(...children){this.children=[];this.append(...children);}
 setAttribute(k,v){this.attrs[k]=String(v);} getAttribute(k){return this.attrs[k];} removeAttribute(k){delete this.attrs[k];}
 contains(el){return this===el||this.children.some(c=>typeof c==='object'&&c.contains?.(el));}
 focus(){focused=this;this.fire('focus');} closest(){return this.tag==='button'?this:this.parent;}
 querySelector(selector){if(selector==='.bt-status')return this.children.flatMap(c=>c.children||[]).find(c=>c.className==='bt-status');if(selector==='button:not([hidden])')return this.children.find(c=>!c.hidden);return extras[selector];}
 getBoundingClientRect(){return {top:120,left:20,right:620,bottom:360,width:600,height:240};}
 scrollBy(arg,y){if(typeof arg==='object')this.scrollLeft+=arg.left||0;else this.scrollTop+=y||0;} scrollIntoView(){} setPointerCapture(){}
 showPopover(){this.open=true;} hidePopover(){this.open=false;} matches(){return !!this.open;}
 requestFullscreen(){document.fullscreenElement=this;for(const f of listeners.fullscreenchange||[])f();return Promise.resolve();}
}
const elements=Object.fromEntries([...html.matchAll(/<([\w]+)[^>]*?\bid="([\w-]+)"/g)].map(m=>[m[2],new Element(m[1])]));
const extras={'.bt-stage':new Element(),'.bt-panel-switch':new Element(),'.sidebar':new Element()};
extras['.bt-panel-switch'].offsetHeight=0;
elements['bt-height'].attrs={'aria-valuemin':'320','aria-valuemax':'1000'};
elements['behavior-data'].textContent=JSON.stringify(data);
elements['bt-asset'].value=data.trees[0].code;
elements['bt-canvas'].width=384;elements['bt-canvas'].height=256;
const paints=[];elements['bt-canvas'].getContext=()=>({clearRect(){},fillRect(){},drawImage(...args){paints.push(args);}});
elements['bt-columns'].offsetHeight=400;elements['bt-columns'].clientWidth=1000;elements['bt-divider'].offsetWidth=18;
elements['bt-node-search'].getBoundingClientRect=()=>({top:150,bottom:186,left:20,right:620,width:600,height:36});
elements['bt-tree-panel'].getBoundingClientRect=()=>({top:80,bottom:850,left:0,right:640,width:640,height:770});
elements['bt-root'].getBoundingClientRect=()=>({top:80,bottom:120,left:0,right:640,width:640,height:40});
elements['bt-tree-panel'].append(elements['bt-branches'],elements['bt-node-search']);
elements['bt-preview-panel'].append(elements['bt-motion']);
const document={hidden:false,fullscreenEnabled:true,fullscreenElement:null,documentElement:{clientWidth:1200},
 get activeElement(){return focused;},getElementById:id=>elements[id],createElement:tag=>new Element(tag),querySelector:s=>extras[s],querySelectorAll:()=>[],
 addEventListener(n,f){(listeners[n]??=[]).push(f);},exitFullscreen(){this.fullscreenElement=null;for(const f of listeners.fullscreenchange||[])f();return Promise.resolve();}};
class Image {set src(value){assert.match(value,/^data:image\/png;base64,/);this.onload();}}
const scope=vm.createContext({document,window:{addEventListener(){},scrollBy(){}},Image,Option:function(t,v){const e=new Element('option');e.textContent=t;e.value=v;return e;},
 MutationObserver:class{observe(){}},ResizeObserver:class{constructor(f){observers.push(f);}observe(){}},
 getComputedStyle:()=>({overflowY:'auto',top:'0'}),innerHeight:900,innerWidth:1200,performance:{now:()=>100},requestAnimationFrame:()=>++serial,cancelAnimationFrame(){}});
vm.runInContext(html.match(/<script type="module">(.*?)<\/script>/s)[1],scope);
const evaluate=source=>vm.runInContext(source,scope),flush=async()=>{for(let n=0;n<5;n++)await Promise.resolve();};
const checks=[];
async function test(name,run){await run();await flush();checks.push(name);}
(async()=>{
 await flush();
 await test('search filtering, keyboard selection and automatic loop',async()=>{
  elements['bt-node-search'].value='idle';elements['bt-node-search'].fire('input');
  assert.equal(evaluate('nodeMenu.hidden'),false);
  assert.ok(elements['bt-node-list'].children.some(e=>!e.hidden));
  elements['bt-node-search'].fire('keydown',{key:'ArrowDown'});elements['bt-node-search'].fire('keydown',{key:'Enter'});await flush();
  assert.equal(evaluate('looping'),true);assert.notEqual(evaluate('animation'),null);assert.equal(evaluate('nodeMenu.hidden'),true);
 });
 await test('same motion preserves position and restarts playback',async()=>{
  evaluate('jumpTo(3); chooseBranch(active)');await flush();assert.equal(evaluate('index'),3);assert.notEqual(evaluate('animation'),null);
 });
 await test('C011 jump moves through an arc and flight previews stop after one pass',async()=>{
  evaluate("chooseBranch(tree.branches.find(branch=>branch.action==='jump'))");await flush();
  const startY=paints.at(-1)[6];
  evaluate('tick(started+450)');await flush();
  assert.ok(paints.at(-1)[6]<startY);
  evaluate('tick(started+ends.at(-1)+1)');await flush();
  assert.equal(evaluate('index===ends.length-1 && animation===null'),true);
  assert.equal(paints.at(-1)[6],startY);
  elements['bt-play'].click();evaluate('tick(started)');await flush();
  assert.equal(evaluate('index'),0);
  for (const name of [
   'runtime_flight_roll_left','runtime_flight_roll_right','sequence-transition_flight','sequence-transition_elastic_soft',
   'sequence-air_turn_cw_full','sequence-air_turn_ccw_full','sequence-air_turn_cw_mid_land','sequence-air_turn_ccw_mid_land'
  ]) {
   scope.motionName=name;evaluate('selectMotion(motionName)');await flush();
   assert.equal(evaluate('looping'),false,name);
   evaluate('startPlayback(); tick(started+ends.at(-1)+1)');await flush();
   assert.equal(evaluate('index===ends.length-1 && animation===null'),true,name);
  }
 });
 await test('a one-way turn stops at its last pose',async()=>{
  elements['bt-asset'].value='C261';elements['bt-asset'].fire('change');
  evaluate("chooseBranch(tree.branches.find(branch=>branch.action==='turn'))");
  await flush();
  assert.equal(evaluate('looping'),false);
  evaluate('tick(started+ends.at(-1)+1)');
  assert.equal(evaluate('index === ends.length-1 && animation === null'),true);
 });
 await test('condition intent, execution record and manual preview remain distinct',async()=>{
  elements['bt-asset'].value='C221';elements['bt-asset'].fire('change');
  evaluate("assess('test')");assert.equal(evaluate('source'),'test');
  const row=evaluate('tree.trace.find(row=>row.intent!==row.action)');assert.ok(row);
  scope.fixture=row;evaluate("facts.forEach(input=>input.checked=fixture.facts.includes(input.value));assess('execution',fixture)");
  assert.equal(evaluate('active.action'),row.action);assert.equal(evaluate('record.intent'),row.intent);
  evaluate('chooseBranch(active)');assert.equal(evaluate('source'),'manual');assert.equal(evaluate('record.intent'),row.intent);
 });
 await test('no results, Escape and IME composition',async()=>{
  elements['bt-node-search'].value='missing-node-123';elements['bt-node-search'].fire('input');
  assert.equal(elements['bt-no-nodes'].hidden,false);
  elements['bt-node-search'].fire('keydown',{key:'Enter',isComposing:true});assert.equal(evaluate('nodeMenu.hidden'),false);
  elements['bt-node-search'].fire('keydown',{key:'Escape'});assert.equal(evaluate('nodeMenu.hidden'),true);
 });
 await test('both draggable separators, keyboard limits and fullscreen',async()=>{
  evaluate('resize(57)');elements['bt-divider'].fire('pointerdown',{button:0,pointerId:1,clientX:100});elements['bt-divider'].fire('pointermove',{pointerId:1,clientX:180});
  assert.ok(evaluate('width')>57);elements['bt-divider'].fire('lostpointercapture');
  elements['bt-height'].fire('pointerdown',{button:0,pointerId:2,clientY:100});elements['bt-height'].fire('pointermove',{pointerId:2,clientY:160});
  assert.equal(elements['bt-columns'].style['--manual-height'],'460px');
  elements['bt-height'].fire('keydown',{key:'End'});assert.equal(elements['bt-columns'].style['--manual-height'],'1000px');
  elements['bt-expand'].click();await flush();assert.equal(document.fullscreenElement,extras['.bt-stage']);
  elements['bt-expand'].click();await flush();assert.equal(document.fullscreenElement,null);
 });
 await test('mobile panel switch pauses and node selection opens preview',async()=>{
  extras['.bt-panel-switch'].offsetHeight=48;evaluate("openPanel('tree')");assert.equal(evaluate('animation'),null);
  evaluate('chooseBranch(active)');await flush();assert.equal(elements['behavior-explorer'].dataset.panel,'preview');assert.notEqual(evaluate('animation'),null);
 });
 assert.ok(paints.length>0);console.log(JSON.stringify({passed:true,checks,scope:'Delivered behavior module; synthetic DOM, no visual browser acceptance'}));
})().catch(e=>{console.error(e);process.exitCode=1;});
