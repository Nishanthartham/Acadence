'use strict';
const $ = id => document.getElementById(id);
let token = '', currentView = 'workspace', sessionEpoch=0;
function showAdmin(admin){$('admin-badge').hidden=!admin;}
async function refreshRoles(){const roles=await api('/users/me/roles');showAdmin(roles.admin===true);}
function notice(text, error=false){$('notice').textContent=text;$('notice').classList.toggle('error',error);}
async function api(path, method='GET', body){
 const headers={'Content-Type':'application/json'};
 if(method!=='GET'){const csrf=await fetch('/api/v1/auth/csrf',{credentials:'same-origin',cache:'no-store'});if(!csrf.ok)throw Error('Could not prepare secure request. Please retry.');const data=await csrf.json();headers[data.headerName]=data.token;}
 const res=await fetch('/api/v1'+path,{method,credentials:'same-origin',headers,...(body?{body:JSON.stringify(body)}:{})});
 const data=await res.json().catch(()=>({}));
 if(!res.ok){if(res.status===401&&token){clearSessionUi();throw Error('Your session expired. Please sign in again.');}throw Error(typeof data.detail==='string'?data.detail:`Request failed (${res.status}). Check the fields and your course permissions.`);}
 return data;
}
function updateAskState(){
 const selected=!!$('course').value;
 $('ask-button').disabled=!selected;
 $('ask-status').textContent=selected?'Ready to ask about this course.':$('course').options.length<=1
  ?'No enrolled courses synced yet. Click Sync materials to import your Canvas courses.'
  :'Select an enrolled course above to ask a question.';
}
function offering(){if(!$('course').value)throw Error('Select an enrolled course first.');return $('course').value;}
function path(suffix){return '/assistant/'+offering()+'/'+suffix;}
function fields(form){return Object.fromEntries(new FormData(form));}
function onForm(id,action){$(id).addEventListener('submit',async e=>{e.preventDefault();const button=e.target.querySelector('button');button.disabled=true;notice('Working…');try{await action(e.target);}catch(err){notice(err.message,true);if(id==='ask')$('ask-status').textContent=err.message;}finally{button.disabled=id==='ask'&&!$('course').value;}});}
function switchView(){currentView='workspace';$('workspace').hidden=!token;}
function clearSessionUi(){sessionEpoch++;token='';$('course').value='';$('records').replaceChildren();sessionStorage.removeItem('acadence-sync-job');$('sync-status').textContent='';$('sync-report').replaceChildren();showAdmin(false);$('canvas-token').value='';$('messages').replaceChildren();$('resources').replaceChildren();$('auth').hidden=false;$('logout').hidden=true;$('identity').textContent='Welcome to Acadence';switchView('workspace');}
async function refreshCourses(){
 const previous=$('course').value,courses=await api('/assistant/offerings');
 $('course').replaceChildren(new Option('Select an enrolled course',''));
 for(const c of courses)$('course').add(new Option(`${c.course_code} · ${c.course_name} · ${c.term_name}`,c.offering_id));
 $('course').value=courses.some(c=>String(c.offering_id)===previous)?previous:(courses.length?String(courses[0].offering_id):'');
 $('empty').hidden=!!courses.length;updateAskState();
 if($('course').value)await Promise.all([resources(),records()]);
}
onForm('login',async form=>{await api('/auth/session','POST',fields(form));sessionEpoch++;token='cookie-session';form.reset();$('auth').hidden=true;$('logout').hidden=false;switchView('workspace');try{const user=await api('/users/me');$('identity').textContent=user.fullName;await refreshRoles();await refreshCourses();notice('Welcome back. Select a course to get started.');}catch(e){notice(e.message,true);}});
onForm('register',async form=>{await api('/users/register','POST',fields(form));form.reset();notice('Account created. Sign in above.');});
async function logout(){try{await api('/auth/logout','POST');clearSessionUi();notice('Signed out.');}catch(error){notice('Could not sign out: '+error.message,true);}}
$('logout').onclick=logout;
$('course').onchange=async()=>{updateAskState();$('messages').replaceChildren();try{if($('course').value)await Promise.all([resources(),records()]);}catch(e){notice(e.message,true);}};
async function resources(){const selected=offering();const rows=await api(path('resources'));if(selected!==$('course').value)return;$('resources').replaceChildren();if(!rows.length)$('resources').textContent='No indexed materials yet. Sync materials and check the sync report.';for(const r of rows){const row=document.createElement('div');row.className='resource';const title=document.createElement('strong');title.textContent=r.title;const info=document.createElement('small');info.textContent=`Indexed · ${new Date(r.updated_at).toLocaleDateString()}`;const remove=document.createElement('button');remove.textContent='Remove';remove.onclick=async()=>{try{await api(`/assistant/${selected}/resources/${r.resource_id}`,'DELETE');await resources();}catch(e){notice(e.message,true);}};row.append(title,info,remove);$('resources').append(row);}}
onForm('upload',async form=>{const endpoint=path('ingest'),file=$('file').files[0];if(file.size>15*1024*1024)throw Error('Choose a PDF or PPTX smaller than 15 MiB.');const content=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file);});const result=await api(endpoint,'POST',{title:file.name,filename:file.name,content_base64:content});form.reset();await resources();notice(result.unchanged?'Document is already up to date.':`Document indexed into ${result.chunks} passages.`);});
function message(text,kind,label){const el=document.createElement('div');el.className='message '+kind;if(label){const small=document.createElement('small');small.textContent=label;el.append(small);}el.append(document.createTextNode(text));$('messages').append(el);el.scrollIntoView({block:'nearest'});return el;}
onForm('ask',async()=>{const endpoint=path('query'),selected=offering(),requestEpoch=sessionEpoch,question=$('question').value.trim();if(!question)throw Error('Enter a question.');message(question,'user','You');$('ask-status').textContent='Looking through your course evidence…';const result=await api(endpoint,'POST',{question});if(requestEpoch!==sessionEpoch||selected!==$('course').value)return;$('question').value='';$('ask-status').textContent='Answer ready. Check the sources below.';const answer=message(result.answer,'answer',`Acadence · ${result.mode==='no_evidence'?'No matching evidence':result.mode==='local'?'Evidence preview':'Answer from synced materials'}`);for(const [i,s] of result.sources.entries()){const el=document.createElement('details');el.className='source';const summary=document.createElement('summary');summary.textContent=`[${i+1}] ${s.title}${s.location&&s.page?' · '+s.location+' '+s.page:''}`;const p=document.createElement('p');p.textContent=s.content;el.append(summary,p);if(s.source_url){try{const url=new URL(s.source_url);if(url.protocol==='https:'){const a=document.createElement('a');a.href=url.href;a.target='_blank';a.rel='noopener noreferrer';a.textContent='Open in Canvas';el.append(a);}}catch{}}answer.append(el);}notice('Answer ready. Expand the sources to check the evidence.');});
document.querySelectorAll('[data-question]').forEach(b=>b.onclick=()=>{$('question').value=b.dataset.question;$('question').focus();});
async function records(){
 const selected=offering(),data=await api(path('records'));if(selected!==$('course').value)return;
 $('records').replaceChildren();$('snapshot-time').textContent=data.last_synced_at?'Last complete sync: '+new Date(data.last_synced_at).toLocaleString():'Sync this course to populate its records.';
 for(const grade of data.grades){const p=document.createElement('p');p.textContent=`Course grade: ${grade.computed_current_grade??'Not posted'} · Score: ${grade.computed_current_score??'Not posted'}`;$('records').append(p);}
 for(const a of data.assignments){const row=document.createElement('details'),title=document.createElement('summary'),body=document.createElement('p');title.textContent=`${a.name} · ${a.submission.grade??'Not graded'}`;body.textContent=`Due: ${a.due_at?new Date(a.due_at).toLocaleString():'No deadline'}\nScore: ${a.submission.score??'Not posted'} / ${a.points_possible??'—'}\n${(a.comments||[]).map(c=>`${c.author_name||'Feedback'}: ${c.comment}`).join('\n')}`;row.append(title,body);$('records').append(row);}
 if(!data.assignments.length)$('records').append(document.createTextNode('No assignments synced yet.'));
}
let syncing=false;
$('sync').onclick=()=>{$('canvas-token').value='';$('sync-dialog').showModal();};
$('sync-close').onclick=()=>{$('canvas-token').value='';$('sync-dialog').close();};
$('sync-dialog').addEventListener('cancel',()=>{$('canvas-token').value='';});
function syncReport(job){
 const r=job.result;let text=job.error||job.progress;
 if(r)text=`${job.status==='completed'?'Sync completed':'Sync completed with issues'}: ${r.courses} courses, ${r.assignments} assignments, ${r.updated} materials updated, ${r.unchanged} unchanged, ${r.errors.length} issues, ${r.skipped.length} skipped.`;
 $('sync-status').textContent=text;$('sync-report').replaceChildren();$('sync-details').hidden=!(r&&(r.errors.length||r.skipped.length));
 if(r)for(const issue of [...r.errors,...r.skipped]){const p=document.createElement('p');p.textContent=`Course ${issue.course_id}: ${issue.category||issue.resource||''} — ${issue.detail||issue.reason}`;$('sync-report').append(p);}
}
async function watchSync(id){
 const syncEpoch=sessionEpoch;syncing=true;$('sync').disabled=true;
 try{while(token&&syncEpoch===sessionEpoch){const job=await api('/assistant/canvas/jobs/'+id);if(syncEpoch!==sessionEpoch)return;syncReport(job);if(!['queued','running'].includes(job.status)){sessionStorage.removeItem('acadence-sync-job');await refreshCourses();notice(job.error||job.progress,job.status!=='completed');return;}await new Promise(resolve=>setTimeout(resolve,2000));}}
 catch(e){if(syncEpoch!==sessionEpoch)return;$('sync-status').textContent=e.message+' Refresh the page to resume checking sync progress.';}
 finally{syncing=false;$('sync').disabled=false;}
}
onForm('sync-form',async()=>{
 const personalToken=$('canvas-token').value.trim();if(!personalToken)throw Error('Enter your Canvas personal access token.');
 $('canvas-token').value='';$('sync-dialog').close();$('sync-status').textContent='Starting sync…';
 const job=await api('/assistant/canvas/sync','POST',{canvas_token:personalToken});sessionStorage.setItem('acadence-sync-job',job.job_id);await watchSync(job.job_id);
});

async function restoreSession(){
 try{
  const res=await fetch('/api/v1/users/me',{credentials:'same-origin',cache:'no-store'});
  if(res.status===401)return;
  if(!res.ok)throw Error('Unable to restore your session. Please sign in again.');
  const user=await res.json();sessionEpoch++;token='cookie-session';$('identity').textContent=user.fullName;
  $('auth').hidden=true;$('logout').hidden=false;switchView('workspace');
  await refreshRoles();await refreshCourses();
  const job=sessionStorage.getItem('acadence-sync-job');if(job)watchSync(job);
 }catch(error){notice(error.message,true);}
}
document.addEventListener('DOMContentLoaded',restoreSession);
