const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../../main/resources/static/app.js'),'utf8');
function setup(){
 const nodes=new Map();
 const get=id=>{
  if(!nodes.has(id))nodes.set(id,{value:'',options:[],textContent:'',disabled:false,handlers:{},
   addEventListener(type,fn){this.handlers[type]=fn;},classList:{toggle(){}},
   querySelector(){return get('ask-button');}});
  return nodes.get(id);
 };
 const context=vm.createContext({document:{getElementById:get,querySelectorAll:()=>[],addEventListener(){}},console});
 vm.runInContext(source,context);
 return {get,context};
}
test('missing enrollment and unselected course show distinct guidance and disable chat',()=>{
 const {get,context}=setup();
 get('course').options=[{}];vm.runInContext('updateAskState()',context);
 assert.equal(get('ask-button').disabled,true);assert.match(get('ask-status').textContent,/No enrolled courses/);
 get('course').options=[{},{}];vm.runInContext('updateAskState()',context);
 assert.match(get('ask-status').textContent,/Select an enrolled course/);
 get('course').value='12';vm.runInContext('updateAskState()',context);
 assert.equal(get('ask-button').disabled,false);
});
test('failed ask shows its error beside the button and preserves the question',async()=>{
 const {get,context}=setup();get('course').value='12';get('question').value='Explain trees';
 vm.runInContext("message=()=>({});api=async()=>{throw Error('Assistant service unavailable. Please retry later.');}",context);
 await get('ask').handlers.submit({preventDefault(){},target:get('ask')});
 assert.match(get('ask-status').textContent,/unavailable/);
 assert.equal(get('question').value,'Explain trees');assert.equal(get('ask-button').disabled,false);
});
test('manual course management is absent from the workspace',()=>{
 const html=fs.readFileSync(path.join(__dirname,'../../main/resources/static/index.html'),'utf8');
 assert.doesNotMatch(html,/id="(?:create-course|create-offering|add-member|canvas-course)"/);
 assert.match(html,/id="sync-dialog"/);
});
test('page reload restores the user from the cookie without requesting credentials',async()=>{
 const {get,context}=setup();let called;
 context.fetch=async(url,options)=>{called={url,options};return {ok:true,status:200,json:async()=>({fullName:'Alex'})};};
 vm.runInContext('refreshRoles=async()=>{};refreshCourses=async()=>{};',context);
 await vm.runInContext('restoreSession()',context);
 assert.equal(called.url,'/api/v1/users/me');assert.equal(called.options.credentials,'same-origin');
 assert.equal(get('identity').textContent,'Alex');assert.equal(get('auth').hidden,true);
 assert.equal(get('workspace').hidden,false);
});
test('website writes use a CSRF header and cookie credentials, not a bearer token',async()=>{
 const {context}=setup();const calls=[];
 context.fetch=async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>url.endsWith('/csrf')?{token:'csrf-value',headerName:'X-XSRF-TOKEN'}:{done:true}};};
 await vm.runInContext("api('/courses','POST',{courseCode:'CS'})",context);
 assert.equal(calls[0].url,'/api/v1/auth/csrf');assert.equal(calls[1].options.headers['X-XSRF-TOKEN'],'csrf-value');
 assert.equal(calls[1].options.credentials,'same-origin');assert.equal(calls[1].options.headers.Authorization,undefined);
});
