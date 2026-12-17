import { backendOrigin, safeSourceUrl } from './core.js';
import { request, ApiError } from './client.js';
const $ = id => document.getElementById(id);
let base = 'http://localhost:8080', auth = null, context = null, epoch = 0, operation = null, polling = false, syncedCourses = [], syncJob = null;
function notice(message, error = false) { $('notice').textContent = message; $('notice').classList.toggle('error', error); }
async function updateControls() {
 $('sync').disabled=!auth||!!syncJob;
 $('send').disabled=!$('offering').value||!!operation;
}
function stop() { operation?.abort(); operation = null; }
function clearConversation() { epoch++; stop(); $('messages').replaceChildren(); }
function displayAuth() {
  $('signed-out').hidden = !!auth; $('signed-in').hidden = !auth;
  $('account').textContent = auth?.email || ''; $('canvas-token').value = '';
}
async function logout() {
  auth = null; clearConversation(); displayAuth();
  syncJob=null;await chrome.storage.session.clear(); notice('Signed out. Session tokens cleared.');
}
async function api(path, options = {}) {
  const session = auth;
  if (!session || session.expiresAt <= Date.now()) { await logout(); throw new ApiError('Your session expired. Sign in again.', 401); }
  try {
    const result = await request(base, '/api/v1' + path, { ...options, token: session.accessToken });
    const current = (await chrome.storage.session.get('auth')).auth;
    if (current?.revision !== session.revision) throw new ApiError('Session changed. Please try again.');
    return result;
  } catch (error) {
    const current = (await chrome.storage.session.get('auth')).auth;
    if (error.status === 401 && current?.revision === session.revision) await logout();
    throw error;
  }
}
async function restoreMapping() {
 const match=syncedCourses.find(c=>c.canvas_course_id===context?.courseId&&c.canvas_origin===context?.origin);
 if(match)$('offering').value=String(match.offering_id);
}
async function refreshOfferings() {
 const previous=$('offering').value;
 syncedCourses=await api('/assistant/offerings');
 $('offering').replaceChildren(new Option('Select a synced course',''));
 for(const c of syncedCourses)$('offering').add(new Option(`${c.course_code} · ${c.course_name}`,String(c.offering_id)));
 $('offering').value=syncedCourses.some(c=>String(c.offering_id)===previous)?previous:(syncedCourses.length?String(syncedCourses[0].offering_id):'');
 if(!syncedCourses.some(c=>String(c.offering_id)===previous))await restoreMapping();
 if(previous!==$('offering').value)clearConversation();
 await updateControls();
 if(!syncedCourses.length)notice('Click Sync materials to import your active Canvas courses.');
}
async function refreshContext() {
  if (polling) return;
  polling = true;
  try {
    const result = await chrome.runtime.sendMessage({ type: 'ACA_CONTEXT' });
    const next = result?.context || null;
    if (JSON.stringify(next) !== JSON.stringify(context)) {
      clearConversation(); context = next; await restoreMapping();

    }
    $('context').textContent = context?.courseId ? `Canvas course ${context.courseId} · ${new URL(context.origin).hostname}` : 'Open a course on UMN Canvas to ask course-specific questions.';
    await updateControls();
  } catch { notice('Extension connection lost. Reload this Canvas page after reloading the extension.', true); }
  finally { polling = false; }
}
async function hydrate() {
  const stored = (await chrome.storage.session.get('auth')).auth;
  auth = stored?.base === base && stored.expiresAt > Date.now() ? stored : null;
  clearConversation(); displayAuth();
  if (stored && !auth) await chrome.storage.session.clear();
  if (auth) {await refreshOfferings();const saved=(await chrome.storage.session.get('syncJob')).syncJob;if(saved&&!syncJob)watchSync(saved);}
}
function selected() {

  const offering = $('offering').value;
  if (!/^[1-9]\d*$/.test(offering)) throw Error('Choose the matching enrolled Acadence offering.');
  const course=syncedCourses.find(c=>String(c.offering_id)===offering);
  return { offering, context: {origin:course?.canvas_origin,courseId:course?.canvas_course_id}, epoch };
}
function busy(value) {
 $('cancel').hidden=!value;for(const id of ['offering','send','reload'])$(id).disabled=value;
}
async function run(action) {
 if(operation)return;const controller=new AbortController();operation=controller;busy(true);
 const timer=setTimeout(()=>controller.abort(),120000);
 try{await action(controller.signal);}catch(error){notice(error.name==='AbortError'?'Request cancelled or timed out.':error.message,true);}
 finally{clearTimeout(timer);if(operation===controller)operation=null;busy(false);await updateControls();}
}
function message(text, type, label) {
  const item = document.createElement('article'); item.className = 'message ' + type;
  const caption = document.createElement('small'); caption.textContent = label;
  item.append(caption, document.createTextNode(text)); $('messages').append(item);
  $('messages').scrollTop = $('messages').scrollHeight; return item;
}
function answer(result, ctx) {
  const item = message(result.answer, 'answer', `Acadence · ${result.mode==='no_evidence'?'No matching evidence':result.mode==='postgres'?'Synced Canvas records':result.mode==='local'?'Evidence preview':'Answer from synced materials'}`);
  for (const [index, source] of (result.sources || []).entries()) {
    const detail = document.createElement('details'), title = document.createElement('summary'), text = document.createElement('p');
    if (source.canvas_course_id && String(source.canvas_course_id) !== String(ctx.courseId)) continue;
    const location = source.page && ['slide','page'].includes(source.location) ? ` · ${source.location} ${source.page}` : '';
    title.textContent = `[${index + 1}] ${source.title}${location}`;
    text.textContent = source.content;
    detail.append(title, text);
    const url = safeSourceUrl(source.source_url, ctx.origin);
    if (url && new URL(url).pathname.startsWith(`/courses/${ctx.courseId}/`)) { const link = document.createElement('a'); link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = 'Open source in Canvas'; detail.append(link); }
    item.append(detail);
  }
}
$('login').onsubmit = async event => {
  event.preventDefault(); const form = event.currentTarget, button = form.querySelector('button'); button.disabled = true;
  try {
    const loginBase = base, loginEpoch = epoch;
    const credentials = Object.fromEntries(new FormData(form));
    const permission = await chrome.permissions.contains({ origins: [loginBase + '/*'] });
    if (!permission) throw Error('Save the server URL above and grant Chrome permission to connect.');
    const result = await request(loginBase, '/api/v1/auth/login', { method: 'POST', body: credentials, signal: AbortSignal.timeout(20000) });
    if (loginBase !== base || loginEpoch !== epoch) throw Error('The server or course context changed. Please sign in again.');
    if (!result.accessToken || !result.userId || !Number.isFinite(result.expiresIn) || result.expiresIn <= 0) throw Error('Invalid sign-in response from Acadence.');
    auth = { base: loginBase, userId: result.userId, email: credentials.email, accessToken: result.accessToken, expiresAt: Date.now() + result.expiresIn * 1000, revision: crypto.randomUUID() };
    await chrome.storage.session.set({ auth });await chrome.storage.session.remove('canvasTokens');
    form.reset(); displayAuth(); await refreshOfferings(); notice('Signed in. Sync materials to refresh your courses, or ask about a saved course.');
  } catch (error) { notice(error.message, true); }
  finally { button.disabled = false; }
};
$('server-form').onsubmit = event => {
  event.preventDefault();
  // Request from the user gesture, before any asynchronous work.
  let next;
  try { next = backendOrigin($('server').value); } catch (error) { notice(error.message, true); return; }
  chrome.permissions.request({ origins: [next + '/*'] }).then(async granted => {
    if (!granted) throw Error('Chrome server permission was not granted.');
    if (next !== base) { await logout(); base = next; await chrome.storage.local.set({ backend: base }); }
    $('server').value = base; $('workspace').href = base; notice('Acadence server saved.');
  }).catch(error => notice(error.message, true));
};
$('offering').onchange=()=>{clearConversation();updateControls();};
$('sync').onclick=()=>{$('canvas-token').value='';$('sync-dialog').showModal();};
$('sync-close').onclick=()=>{$('canvas-token').value='';$('sync-dialog').close();};
$('sync-dialog').addEventListener('cancel',()=>{$('canvas-token').value='';});
function syncReport(job){
 const r=job.result;let text=job.error||job.progress;
 if(r && !['queued','running','failed'].includes(job.status))text=`${job.status==='completed'?'Sync completed':'Sync completed with issues'}: ${r.courses} courses, ${r.assignments} assignments, ${r.updated} materials updated, ${r.unchanged} unchanged, ${r.errors.length} issues, ${r.skipped.length} skipped.`;
 $('sync-status').textContent=text;$('sync-report').replaceChildren();$('sync-details').hidden=!(r&&(r.errors.length||r.skipped.length||r.audit?.length));
 for (const a of r?.audit || []) {
   const line = document.createElement('p');
   line.textContent = `Course ${a.course_id} · ${a.discovered} discovered · ${a.downloaded} downloaded · ${a.parsed} parsed · ${a.chunks} new chunks · ${a.embeddings} stored embeddings`;
   if (a.files) {
     const f = a.files;
     line.textContent += ` · Files: ${f.downloaded}/${f.attempted} downloaded, ${f.indexed} indexed, ${f.reused} reused, ${f.failed} failed`;
   }
   if (a.fallback_resources) {
     line.textContent += ` · ${a.fallback_resources} resources saved with local embeddings after provider errors`;
   }
   $('sync-report').append(line);
 }
 if(r)for(const issue of [...r.errors,...r.skipped]){const p=document.createElement('p');p.textContent=`Course ${issue.course_id}: ${issue.category||issue.resource||''} — ${issue.detail||issue.reason}`;$('sync-report').append(p);}
}
async function watchSync(id){
 const revision=auth?.revision;syncJob=id;await updateControls();
 try{while(auth?.revision===revision){const job=await api('/assistant/canvas/jobs/'+id);syncReport(job);if(!['queued','running'].includes(job.status)){await chrome.storage.session.remove('syncJob');await refreshOfferings();notice(job.error||job.progress,job.status!=='completed');return;}await new Promise(resolve=>setTimeout(resolve,2000));}}
 catch(error){$('sync-status').textContent=error.message+' Reopen Acadence to resume checking progress.';}
 finally{if(syncJob===id)syncJob=null;await updateControls();}
}
$('sync-form').onsubmit=async event=>{
 event.preventDefault();if(syncJob)return;const personalToken=$('canvas-token').value.trim();if(!personalToken)return;
 $('canvas-token').value='';$('sync-dialog').close();$('sync').disabled=true;$('sync-status').textContent='Starting sync…';
 try{const job=await api('/assistant/canvas/sync',{method:'POST',body:{canvas_token:personalToken},signal:AbortSignal.timeout(20000)});await chrome.storage.session.set({syncJob:job.job_id});await watchSync(job.job_id);}
 catch(error){$('sync-status').textContent=error.message;notice(error.message,true);}finally{await updateControls();}
};
$('ask').onsubmit = event => {
  event.preventDefault(); run(async signal => {
    const snapshot = selected(), question = $('question').value.trim();
    if (!question) throw Error('Enter a question.');
    if (snapshot.epoch !== epoch) return;
    message(question, 'user', 'You'); notice('Looking through your course evidence…');
    const result = await api(`/assistant/${snapshot.offering}/query`, { method: 'POST', body: { question }, signal });
    if (snapshot.epoch !== epoch) return;
    $('question').value = ''; answer(result, snapshot.context); notice(result.sources?.length ? 'Expand each source to inspect the passage.' : result.mode==='postgres' ? (result.last_synced_at ? 'From your last Canvas snapshot.' : 'No complete course sync recorded. Records may be incomplete.') : 'Check sync status for missing materials.');
  });
};
$('cancel').onclick = () => operation?.abort();
$('reload').onclick = () => run(async () => { await refreshOfferings(); notice('Enrolled offerings refreshed.'); });
$('logout').onclick = () => logout().catch(error => notice(error.message, true));
function closePanel() { if (window.parent !== window) window.parent.postMessage({ type: 'ACA_CLOSE' }, '*'); else window.close(); }
$('close').onclick = closePanel;
document.addEventListener('keydown', event => { if (event.key === 'Escape') closePanel(); });
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'session' && changes.auth && changes.auth.newValue?.revision !== auth?.revision) hydrate().catch(error => notice(error.message, true));

  if (area === 'local' && changes.backend && changes.backend.newValue !== base) {
    base = changes.backend.newValue || 'http://localhost:8080'; $('server').value = base; $('workspace').href = base;
    hydrate().catch(error => notice(error.message, true));
  }
});
(async () => {
  await chrome.storage.session.setAccessLevel({ accessLevel: 'TRUSTED_CONTEXTS' });
  await chrome.storage.local.setAccessLevel({ accessLevel: 'TRUSTED_CONTEXTS' });
  base = backendOrigin((await chrome.storage.local.get('backend')).backend || base);
  $('server').value = base; $('workspace').href = base;
  await refreshContext(); await hydrate();
  setInterval(() => {
    refreshContext();
    if (auth && auth.expiresAt <= Date.now()) logout().then(() => notice('Your session expired. Sign in again.')).catch(() => {});
  }, 1500);
})().catch(error => notice(error.message, true));
