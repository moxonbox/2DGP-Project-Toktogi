// Delivered component interaction proof without browser or game execution.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8');
class Element {
 constructor(attrs={}){this.attrs={...attrs};this.events={};this.value=attrs.value||'';this.hidden='hidden' in attrs;this.textContent='';this.dataset={};for(const [k,v] of Object.entries(attrs))if(k.startsWith('data-'))this.dataset[k.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]=v;this.classList={toggle(){}};}
 addEventListener(name,fn){(this.events[name]??=[]).push(fn);}setAttribute(k,v){this.attrs[k]=String(v);}getAttribute(k){return this.attrs[k];}focus(){}
 fire(name,props={}){for(const f of this.events[name]||[])f({preventDefault(){},...props});}click(){this.fire('click');}
}
const attrs=t=>Object.fromEntries([...t.matchAll(/([\w-]+)="([^"]*)"/g)].map(x=>[x[1],x[2]]));
const nodes=[...html.matchAll(/<(?:div|button|input|output|strong|span)[^>]*>/g)].map(x=>{const a=attrs(x[0]);if(/\bhidden(?: |>)/.test(x[0]))a.hidden='';return new Element(a);});
const ids=Object.fromEntries(nodes.filter(n=>n.attrs.id).map(n=>[n.attrs.id,n]));
const root=ids['toktogi-combat-flow'];root.querySelector=s=>ids[s.slice(1)];root.querySelectorAll=s=>nodes.filter(n=>s==='[data-combat-node]'?n.dataset.combatNode:s==='[data-time]'?n.dataset.time:n.attrs.role==='tab'&&n.attrs.id?.startsWith('tc-'));
const script=html.match(/<script data-combat-diagram>(.*?)<\/script>/s)[1];
vm.runInNewContext(script,{document:{getElementById:id=>ids[id]},window:{}});
const checks=[];
assert.match(ids['tc-time-value'].textContent,/100ms/);assert.equal(ids['tc-query'].textContent,'타격 조회 가능');checks.push('initial active interval');
for(const [t,label] of [[77,'새 타격 조회 없음'],[78,'타격 조회 가능'],[161,'타격 조회 가능'],[162,'새 타격 조회 없음'],[360,'새 타격 조회 없음']]){ids['tc-time'].value=t;ids['tc-time'].fire('input');assert.equal(ids['tc-query'].textContent,label);}checks.push('78 inclusive / 162 exclusive');
ids['tc-fish-tab'].click();assert.equal(ids['tc-fish'].hidden,false);assert.equal(ids['tc-attack'].hidden,true);assert.equal(ids['tc-selected'].textContent,'공통 반격 확정');checks.push('C261 panel and common hook');
nodes.find(n=>n.dataset.combatNode==='recover').click();assert.match(ids['tc-description'].textContent,/kind=submerge/);nodes.find(n=>n.dataset.combatNode==='exposure').click();assert.match(ids['tc-description'].textContent,/노출종료/);checks.push('recovery and exposure selection');
ids['tc-hit-tab'].click();for(const [t,word] of [[350,'경직 +'],[360,'경직 해제'],[850,'재피격 방지 해제']]){ids['tc-hit-time'].value=t;ids['tc-hit-time'].fire('input');assert.ok(ids['tc-hit-value'].textContent.includes(word));}checks.push('independent stun and immunity clocks');
ids['tc-fish-tab'].fire('keydown',{key:'ArrowLeft'});assert.equal(ids['tc-hit'].hidden,false);checks.push('keyboard panel navigation');
console.log(JSON.stringify({passed:true,checks,scope:'Synthetic DOM; no browser visual acceptance'}));
