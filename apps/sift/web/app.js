'use strict';
const $ = id => document.getElementById(id);
let selected = null, next = null, unitNext = null;
function node(tag, text, parent) { const n = document.createElement(tag); n.textContent = text; if(parent) parent.append(n); return n; }
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const result = await response.json();
  if(!response.ok) throw new Error(result.error + (result.message ? ': '+result.message : ''));
  return result;
}
function status(text) { $('status').textContent = text; }
async function action(path, body) { try { const result=await api(path,body); status(result.job_id ? 'Job started: '+result.job_id : result.status); await jobs(); return result; } catch(e) {status(e.message);} }
$('ingest').onclick = () => action('/api/ingest',{path:$('path').value,corpus:$('corpus').value});
$('chat').onsubmit = async event => {
  event.preventDefault();
  const message=$('message').value;
  node('p','You: '+message,$('conversation'));
  status('Submitting request…');
  const result=await action('/api/chat',{message,corpus:$('corpus').value,exhaustive:$('exhaustive').checked,findings_job:$('use-findings').checked?selected:null});
  if(result) { node('p','Sift: '+result.answer,$('conversation')); if(result.notice) node('p',result.notice,$('conversation')); if(result.job_id) await select(result.job_id); }
};
async function jobs() {
  const data=await api('/api/jobs'); $('jobs').replaceChildren();
  for(const job of data.items) {
    const box=node('article','',$('jobs'));
    const isActive=data.active.includes(job.id);
    node('strong',job.kind+' · '+job.status+(job.status==='running' && !isActive ? ' (interrupted; resume available)' : ''),box);
    node('p',job.request || 'Import '+job.details.corpus,box);
    node('p',`${job.processed || 0}${job.total_threads ? '/'+job.total_threads : ''} ${job.kind==='ingest'?'files':'threads'} completed · ${job.failed || 0} failed · ${job.findings || 0} findings`,box);
    if(job.error) node('p','Error category: '+job.error,box);
    if(job.fallback_pages) node('p',job.fallback_pages+' pages used generic HTML extraction; review page chrome.',box);
    const view=node('button','Review',box);view.onclick=()=>select(job.id);
    if(isActive) {const pause=node('button','Pause',box);pause.onclick=()=>action('/api/pause',{job_id:job.id});}
    else if(job.status!=='complete') {const resume=node('button','Resume / retry failures',box);resume.onclick=()=>action('/api/resume',{job_id:job.id});}
  }
}
async function select(id) { selected=id;next=null;unitNext=null;$('findings').replaceChildren();$('units').replaceChildren();await findings();await units(); }
async function findings() {
  try {
    const data=await api('/api/findings?job='+encodeURIComponent(selected)+(next?'&after='+encodeURIComponent(JSON.stringify(next)):''));
    $('result-info').textContent=data.total+' saved findings. Evidence-backed model assessments require review; overlap can produce duplicate occurrences.';
    for(const finding of data.items) {
      const box=node('article','',$('findings'));node('strong',finding.summary,box);
      node('p',finding.thread_key+' · '+finding.assessment,box);node('pre',JSON.stringify(finding.facts,null,2),box);
      for(const evidence of finding.evidence) {node('p',evidence.post_id+' · offset '+evidence.source_start,box);node('blockquote',evidence.quote,box);}
    }
    next=data.next;$('more').hidden=data.items.length<50;
  }catch(e){status(e.message);}
}
async function units() {
  try {
    const data=await api('/api/units?job='+encodeURIComponent(selected)+(unitNext?'&after='+encodeURIComponent(JSON.stringify(unitNext)):''));
    for(const item of data.items) {const box=node('article','',$('units'));node('strong',item.status+' · '+item.details.thread_id,box);if(item.details.error)node('p','Error category: '+item.details.error,box);if(item.details.context_split)node('p','Thread processed in multiple windows. Distant references may require a follow-up pass.',box);for(const note of item.details.notes||[])node('p',note,box);}
    unitNext=data.next;$('more-units').hidden=data.items.length<50;
  }catch(e){status(e.message);}
}
$('more').onclick=findings;$('more-units').onclick=units;
jobs().catch(e=>status(e.message));
setInterval(()=>jobs().catch(e=>status(e.message)),5000);

async function models() {
  try {
    const data=await api('/api/models'); $('model').replaceChildren();
    for(const name of data.models) {const option=node('option',name,$('model'));option.value=name;option.selected=name===data.selected;}
    $('model-status').textContent='Selected: '+data.selected+'. Models load when you submit a request.';
  }catch(e){$('model-status').textContent='Cannot list models: '+e.message;}
}
$('refresh-models').onclick=models;
$('connect-model').onclick=async()=>{const result=await action('/api/model',{model:$('model').value});if(result)$('model-status').textContent=result.status;};
models();
