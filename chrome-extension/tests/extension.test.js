import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { canvasContext, backendOrigin, safeSourceUrl } from '../core.js';
import { request } from '../client.js';

test('only real UMN HTTPS course URLs supply course context', () => {
  assert.deepEqual(canvasContext('https://canvas.umn.edu/courses/123/assignments/456'), {origin:'https://canvas.umn.edu',courseId:123});
  assert.equal(canvasContext('https://umn.instructure.com/courses/27').courseId,27);
  assert.equal(canvasContext('https://canvas.umn.edu/dashboard').courseId,null);
  for (const url of ['http://canvas.umn.edu/courses/1','https://canvas.umn.edu.evil.test/courses/1','https://evil.test/courses/1','https://canvas.umn.edu:444/courses/1','https://user:pass@canvas.umn.edu/courses/1']) assert.equal(canvasContext(url),null);
  assert.equal(canvasContext('https://canvas.umn.edu/courses/9007199254740993').courseId,null);
});
test('backend allows HTTPS and loopback development, rejects credential exfiltration tricks', () => {
  assert.equal(backendOrigin(' http://localhost:8080/ '),'http://localhost:8080');
  assert.equal(backendOrigin('https://acadence.example.edu'),'https://acadence.example.edu');
  for (const url of ['http://example.edu','https://user:password@example.edu','https://example.edu/api','https://example.edu/?secret=1','javascript:alert(1)','https://example.edu/#secret']) assert.throws(()=>backendOrigin(url));
});
test('citations allow only HTTPS source links on the current Canvas origin', () => {
  assert.equal(safeSourceUrl('https://canvas.umn.edu/courses/1/files/2','https://canvas.umn.edu'),'https://canvas.umn.edu/courses/1/files/2');
  for(const url of ['javascript:alert(1)','https://evil.test/','https://u:p@canvas.umn.edu/','http://canvas.umn.edu/']) assert.equal(safeSourceUrl(url,'https://canvas.umn.edu'),null);
});
test('API requests carry explicit bearer auth, omit cookies and reject redirects', async t => {
  let seen;
  t.mock.method(globalThis,'fetch',async (url,options)=>{seen={url,options};return new Response(JSON.stringify({answer:'hello'}),{status:200});});
  const result=await request('http://localhost:8080','/api/v1/assistant/1/query',{token:'test-token',method:'POST',body:{question:'why'}});
  assert.equal(result.answer,'hello');assert.equal(seen.url,'http://localhost:8080/api/v1/assistant/1/query');
  assert.equal(seen.options.credentials,'omit');assert.equal(seen.options.redirect,'error');assert.equal(seen.options.headers.Authorization,'Bearer test-token');
  assert.equal(JSON.parse(seen.options.body).question,'why');
  await assert.rejects(request('https://example.edu','https://evil.test'),/Invalid API route/);
});
test('API errors preserve status but suppress network details',async t=>{
  t.mock.method(globalThis,'fetch',async()=>new Response(JSON.stringify({detail:'Access denied'}),{status:403}));
  await assert.rejects(request('http://localhost:8080','/api/v1/assistant/1/resources'),e=>e.status===403&&e.message==='Access denied');
  globalThis.fetch=async()=>{throw Error('secret diagnostics');};
  await assert.rejects(request('http://localhost:8080','/api/v1/assistant/1/resources'),e=>!e.message.includes('secret diagnostics'));
});
test('manifest limits injection, excludes external messaging and packages referenced assets',async()=>{
  const manifest=JSON.parse(await readFile(new URL('../manifest.json',import.meta.url)));
  assert.equal(manifest.manifest_version,3);assert.equal(manifest.externally_connectable,undefined);
  assert.deepEqual(manifest.permissions,['storage']);
  assert.equal(manifest.content_scripts[0].all_frames,false);
  assert.deepEqual(manifest.content_scripts[0].matches,['https://canvas.umn.edu/*','https://umn.instructure.com/*']);
  assert.deepEqual(manifest.web_accessible_resources[0].resources,['panel.html']);
  for(const name of ['panel.html','panel.js','panel.css','background.js','content.js','core.js','client.js']) assert.ok((await readFile(new URL('../'+name,import.meta.url))).length);
});

test('background only returns trusted tab context to packaged panel, never arbitrary API proxy',async t=>{
  const original=globalThis.chrome; t.after(()=>{globalThis.chrome=original;});
  let listener; const access=[];
  globalThis.chrome={runtime:{id:'own-id',onMessage:{addListener:fn=>{listener=fn;}}},
    storage:{session:{setAccessLevel:async value=>{access.push(value);}},local:{setAccessLevel:async value=>{access.push(value);}}},
    tabs:{get:async id=>({id,url:'https://canvas.umn.edu/courses/123'}),query:async()=>[{id:5,url:'https://evil.test/courses/9'}]}};
  await import('../background.js');
  const trusted={id:'own-id',url:'chrome-extension://own-id/panel.html',tab:{id:4}};
  assert.equal(listener({type:'FETCH',url:'https://evil.test'},trusted,()=>{}),false);
  assert.equal(listener({type:'ACA_CONTEXT'},{...trusted,url:'https://canvas.umn.edu/panel.html'},()=>{}),false);
  assert.equal(listener({type:'ACA_CONTEXT'},{...trusted,id:'other-id'},()=>{}),false);
  const response=await new Promise(resolve=>listener({type:'ACA_CONTEXT'},trusted,resolve));
  assert.equal(response.context.courseId,123);
  const popup=await new Promise(resolve=>listener({type:'ACA_CONTEXT'},{id:'own-id',url:trusted.url},resolve));
  assert.equal(popup.context,null);
  assert.equal(access.length,2);assert.ok(access.every(v=>v.accessLevel==='TRUSTED_CONTEXTS'));
});

test('sync discovers courses without a selected offering and clears the entered token',async()=>{
 const vm=await import('node:vm');const nodes=new Map();const get=id=>{
  if(!nodes.has(id))nodes.set(id,{value:'',textContent:'',disabled:false,classList:{toggle(){}},addEventListener(){},close(){}});
  return nodes.get(id);
 };
 const state={};const sandbox=vm.createContext({document:{getElementById:get,addEventListener(){}},
  chrome:{storage:{session:{set:async values=>Object.assign(state,values)},onChanged:{addListener(){}}}},AbortSignal});
 let source=await readFile(new URL('../panel.js',import.meta.url),'utf8');source=source.replace(/^import .*;\n/gm,'');source=source.slice(0,source.lastIndexOf('(async () => {'));
 vm.runInContext(source,sandbox);
 let sent; sandbox.capture=(path,options)=>{sent={path,options};return {job_id:'test-job'};};
 vm.runInContext("auth={revision:'test'};api=async(p,o)=>capture(p,o);watchSync=async()=>{};",sandbox);
 get('canvas-token').value='fixture-token';
 await get('sync-form').onsubmit({preventDefault(){}});
 assert.equal(sent.path,'/assistant/canvas/sync');assert.equal(sent.options.body.canvas_token,'fixture-token');
 assert.equal(sent.options.body.canvas_course_id,undefined);assert.equal(get('canvas-token').value,'');assert.equal(state.syncJob,'test-job');
 const html=await readFile(new URL('../panel.html',import.meta.url),'utf8');assert.doesNotMatch(html,/Connect token|Canvas connection/);
});

test('panel close control asks the parent Canvas overlay to close',async()=>{
 const vm=await import('node:vm');
 const nodes=new Map();const get=id=>{
  if(!nodes.has(id))nodes.set(id,{value:'',textContent:'',disabled:false,classList:{toggle(){}},addEventListener(){},querySelectorAll:()=>[],setAttribute(){},removeAttribute(){}});
  return nodes.get(id);
 };
 const messages=[];
 const panelWindow={};
 panelWindow.parent={postMessage:(message,targetOrigin)=>messages.push({message,targetOrigin})};
 const sandbox=vm.createContext({window:panelWindow,document:{getElementById:get,addEventListener(){}},
  chrome:{storage:{session:{get:async()=>({}),setAccessLevel:async()=>{}},local:{setAccessLevel:async()=>{}},onChanged:{addListener(){}}}},
  setTimeout,clearTimeout,syncBlockedReason:()=>''});
 let source=await readFile(new URL('../panel.js',import.meta.url),'utf8');
 source=source.replace(/^import .*;\n/gm,'');source=source.slice(0,source.lastIndexOf('(async () => {'));
 vm.runInContext(source,sandbox);
 get('close').onclick();
 assert.equal(messages.length,1);
 assert.equal(messages[0].message.type,'ACA_CLOSE');
 assert.equal(messages[0].targetOrigin,'*');
});

test('sign-in prevents navigation and panel startup elements are present',async()=>{
 const html=await readFile(new URL('../panel.html',import.meta.url),'utf8');
 for(const id of ['context','notice','server-form','server','workspace','login','signed-out','signed-in'])
  assert.match(html,new RegExp(`id="${id}"`));

 const vm=await import('node:vm');
 const nodes=new Map();const get=id=>{
  if(!nodes.has(id))nodes.set(id,{value:'',textContent:'',hidden:false,disabled:false,classList:{toggle(){}},
   querySelector:()=>get('login-button'),replaceChildren(){},add(){},reset(){},addEventListener(){},querySelectorAll:()=>[],setAttribute(){},removeAttribute(){}});
  return nodes.get(id);
 };
 const state={auth:null,canvasTokens:{}};
 const storage={get:async key=>Array.isArray(key)?Object.fromEntries(key.map(name=>[name,state[name]])):{[key]:state[key]},
  set:async values=>Object.assign(state,values),remove:async key=>{delete state[key];},clear:async()=>{state.auth=null;state.canvasTokens={};}};
 const calls=[];
 const sandbox=vm.createContext({document:{getElementById:get,addEventListener(){}},
  chrome:{permissions:{contains:async()=>true},storage:{session:storage,local:{get:async()=>({mappings:{}})},onChanged:{addListener(){}}}},
  request:async(base,path)=>{calls.push(path);return path.endsWith('/auth/login')?{accessToken:'jwt',userId:7,expiresIn:900}:[];},
  FormData:class{[Symbol.iterator](){return [['email','student@example.edu'],['password','password']][Symbol.iterator]();}},
  Option:class{},crypto:{randomUUID:()=> 'revision'},AbortSignal,AbortController,setTimeout,clearTimeout,
  backendOrigin:value=>value,mappingKey:()=>'',safeSourceUrl:()=>null,syncBlockedReason:()=>''});
 let source=await readFile(new URL('../panel.js',import.meta.url),'utf8');
 source=source.replace(/^import .*;\n/gm,'');source=source.slice(0,source.lastIndexOf('(async () => {'));
 vm.runInContext(source,sandbox);
 let prevented=false;
 await get('login').onsubmit({preventDefault(){prevented=true;},currentTarget:get('login')});
 assert.equal(prevented,true);
 assert.deepEqual(calls,['/api/v1/auth/login','/api/v1/assistant/offerings']);
 assert.equal(state.auth.accessToken,'jwt');
 assert.equal(get('signed-out').hidden,true);
 assert.equal(get('signed-in').hidden,false);
});

test('expanded evidence preserves slide, excerpt and course, rejects wrong-course links', async()=>{
  const vm=await import('node:vm');
  const panel=await readFile(new URL('../panel.js',import.meta.url),'utf8');
  const node=tag=>({tag,children:[],append(...children){this.children.push(...children);}});
  const article=node('article');
  const sandbox=vm.createContext({document:{createElement:node},message:()=>article,safeSourceUrl,URL});
  vm.runInContext(panel.slice(panel.indexOf('function answer('),panel.indexOf("$('login').onsubmit")),sandbox);
  const source={title:'Indexing.pptx',location:'slide',page:12,content:'A leaf splits.',canvas_course_id:10,
    source_url:'https://canvas.umn.edu/courses/10/files/4'};
  sandbox.answer({answer:'A leaf splits [1]',sources:[source,{...source,canvas_course_id:20},
    {...source,page:null,source_url:'https://canvas.umn.edu/courses/20/files/4'}]},
    {origin:'https://canvas.umn.edu',courseId:10});
  assert.equal(article.children.length,2);
  const [summary,text,link]=article.children[0].children;
  assert.equal(summary.textContent,'[1] Indexing.pptx · slide 12');
  assert.equal(text.textContent,source.content);
  assert.equal(link.href,source.source_url);
  assert.equal(article.children[1].children.length,2);
  assert.equal(article.children[1].children[0].textContent,'[3] Indexing.pptx');
});

test('partial course results keep running status and distinguish files from page downloads', async()=>{
  const vm=await import('node:vm');
  const panel=await readFile(new URL('../panel.js',import.meta.url),'utf8');
  const lines=[];
  const nodes={'sync-report':{replaceChildren(){lines.length=0;},append(node){lines.push(node.textContent);}},'sync-status':{},'sync-details':{}};
  const sandbox=vm.createContext({$:id=>nodes[id],document:{createElement:()=>({})}});
  vm.runInContext(panel.slice(panel.indexOf('function syncReport('),panel.indexOf('async function watchSync(')),sandbox);
  const files={attempted:3,downloaded:0,indexed:0,reused:0,failed:3};
  sandbox.syncReport({status:'running',progress:'Syncing course 2 of 7',result:{errors:[],skipped:[],audit:[
    {course_id:1,discovered:11,downloaded:8,parsed:8,chunks:0,embeddings:0,files}]}});
  assert.equal(nodes['sync-status'].textContent,'Syncing course 2 of 7');
  assert.match(lines[0],/Files: 0\/3 downloaded, 0 indexed, 0 reused, 3 failed/);
});
