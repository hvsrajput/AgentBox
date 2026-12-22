import {$,h,icon,button,code,empty,query,cap,timezone,setTimezone,timezonePreference} from "./ui.js";
import {traceView,replayView,policyView,monitorView,auditView,historyView} from "./views.js";
import {evaluationView,printableEvaluation} from "./evaluation.js";

const routes = [
  ["trace","Trace viewer","trace",traceView],["replay","Replay","replay",replayView],
  ["policy","Policy simulator","policy",policyView],["monitor","Live monitor","live",monitorView],
  ["audit","Audit report","audit",auditView],["history","Run History","audit",historyView],
  ["evaluation","Evaluation","policy",evaluationView]
];
const defaultPolicy = () => ({tools:{allowed:[],shell:{allowed_commands:[]},require_approval:[]},
  budget:{max_tool_calls:0,max_seconds:0}});
const s = {
  route:"trace", runs:[], run:null, selected:null, detail:null, filter:"all", search:"", offset:0, timeline:null,
  position:1, replayDetail:null, frames:null, speed:1, compress:true, playing:false,
  policy:null, simulation:null, policyError:"", policyEvent:null, policyOffset:0,
  audit:null, finding:null, auditOffset:0, focusFinding:null,
  agents:[], agent:"", logs:[], cursor:0, gap:false, pausedLogs:null, follow:true, liveType:"", liveStatus:"",
  liveSearch:"", liveProblem:"", history:null, historyEnabled:false, historyPage:0, historyProblem:"",
  historyFilters:{search:"",status:"",tool:"",from:"",to:"",sort:"recent"}, marked:new Set(), connection:"Connecting",
  evalCatalog:null,evaluation:null,evalFollow:true,evalRequested:null,evalSelected:0,evalExpanded:new Set(),
  evalProblem:"",evalFilters:{search:"",category:"",result:"",sort:"recorded"}
};
let token="", generation=0, choosing=0, replaySerial=0, policySerial=0, toastTimer, playbackTimer, requestTimer,
    monitorTimer, historyTimer, monitorRepeat=0, connecting, monitorActive=false, lastTimelineSelection;
const revisions=new Map(), perRun=new Map();
const runRoute=(suffix="")=>`/api/runs/${encodeURIComponent(s.run.key)}${suffix}`;
const errorText=(err)=>cap(err?.message||"Local request failed.",260);
const snapshot=(value)=>JSON.stringify(value);

function rememberHistory(){
  if(s.route!=="history")return;
  window.history.replaceState({...window.history.state,agentboxHistory:{
    filters:{...s.historyFilters},page:s.historyPage,marked:[...s.marked]}}, "");
}
function restoreHistory(){
  const saved=window.history.state?.agentboxHistory;
  if(!saved)return;
  for(const key of Object.keys(s.historyFilters)){
    if(typeof saved.filters?.[key]==="string")s.historyFilters[key]=saved.filters[key].slice(0,180);
  }
  if(Number.isInteger(saved.page)&&saved.page>=0&&saved.page<=999)s.historyPage=saved.page;
  if(Array.isArray(saved.marked))s.marked=new Set(saved.marked.slice(0,50).filter(id=>typeof id==="string"));
}

function render() {
  const focused=document.activeElement;
  const focusId=focused?.id;
  const selection=focused instanceof HTMLInputElement && ["search","text"].includes(focused.type)?
    [focused.selectionStart,focused.selectionEnd]:null;
  const scroll=$("terminal")?.scrollTop??0;
  const frameScroll=document.querySelector(".steps")?.scrollLeft??0;
  const timelineScroll=document.querySelector(".event-list")?.scrollTop??0;
  const tableScroll=document.querySelector(".table-scroll")?.scrollLeft??0;
  for(const link of $("nav").children) {
    const active=link.hash===`#/${s.route}`;
    link.classList.toggle("active",active);
    if(active) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
  const connected=s.connection==="Online";
  $("connection").replaceChildren(h("i",{class:`dot ${connected?"g":s.connection==="Connecting"?"live":""}`}),s.connection);
  const source=s.route==="evaluation"?"Saved evaluator output":s.route==="history"?"Local execution history":s.run?.source??"Local console";
  $("source").textContent=`${source} · ${connected?"Offline-capable · local connection":s.connection}`;
  const view=routes.find(([route])=>route===s.route)[3];
  $("content").replaceChildren(...view(s,actions).filter(Boolean));
  const table=$("content").querySelector(".table-scroll");
  if(table)table.scrollLeft=tableScroll;
  if(focusId&&!document.activeElement.closest("dialog")) {
    const next=$(focusId);
    if(next){
      next.focus({preventScroll:true});
      if(selection && next instanceof HTMLInputElement) next.setSelectionRange(...selection);
    }
  }
  const terminal=$("terminal");
  if(terminal) terminal.scrollTop=s.follow?terminal.scrollHeight:scroll;
  const events=document.querySelector(".event-list");
  if(events){
    events.scrollTop=timelineScroll;
    const selected=events.querySelector(".selected");
    if(selected&&lastTimelineSelection!==`${s.run?.key}:${s.selected}`){
      const top=selected.offsetTop-events.firstElementChild.offsetTop;
      if(top<events.scrollTop || top+selected.offsetHeight>events.scrollTop+events.clientHeight){
        events.scrollTop=Math.max(0,top-events.clientHeight/3);
      }
      lastTimelineSelection=`${s.run?.key}:${s.selected}`;
    }
  }
  const sequence=document.querySelector(".steps");
  if(sequence) {
    sequence.scrollLeft=frameScroll;
    const current=$(`frame-${s.position}`);
    if(current){
      const left=current.offsetLeft-sequence.children[0].offsetLeft;
      if(left<sequence.scrollLeft) sequence.scrollLeft=left;
      if(left+current.offsetWidth>sequence.scrollLeft+sequence.clientWidth){
        sequence.scrollLeft=left+current.offsetWidth-sequence.clientWidth;
      }
    }
  }
}
function toast(message) {
  clearTimeout(toastTimer);
  $("message").replaceChildren(h("div",{class:"toast"},message));
  toastTimer=setTimeout(()=>$("message").replaceChildren(),3800);
}
function dialog(title,body) {
  const modal=$("dialog");
  if(modal.open) modal.close();
  modal.replaceChildren(h("div",{class:"panelhead"},h("h2",{id:"dialog-title"},title),
    button("CLOSE ×",()=>modal.close(),{small:true})),h("div",{class:"pad"},body));
  modal.showModal();
}
async function session() {
  if(connecting) return connecting;
  connecting=(async()=>{
    const response=await fetch("/api/session",{signal:AbortSignal.timeout(5000)});
    if(!response.ok) throw new Error("The local backend is unavailable.");
    const data=await response.json();
    token=data.token;
    s.historyEnabled=data.history;
    s.connection="Online";
  })();
  try {await connecting;} finally {connecting=null;}
}
async function api(path,{raw,body,mode="json"}={},retry=true) {
  if(!token) await session();
  const headers={"X-AgentBox-Token":token};
  if(body!==undefined||raw!==undefined) headers["Content-Type"]="application/json";
  let response;
  try {
    response=await fetch(path,{headers,method:body!==undefined||raw!==undefined?"POST":"GET",
      body:raw??(body!==undefined?JSON.stringify(body):undefined),signal:AbortSignal.timeout(8500)});
  } catch(err) {
    s.connection="Disconnected";
    throw new Error("Backend disconnected. Check that the local console is running.",{cause:err});
  }
  if(response.status===403&&retry){
    token="";
    await session();
    return api(path,{raw,body,mode},false);
  }
  if(!response.ok){
    const payload=await response.json().catch(()=>({}));
    throw new Error(payload.error||"The local backend rejected the request.");
  }
  s.connection="Online";
  if(mode==="blob") return response.blob();
  if(mode==="text") return response.text();
  return response.json();
}
async function load(slot,path,apply,fail=err=>toast(errorText(err))) {
  const revision=(revisions.get(slot)||0)+1, current=generation;
  revisions.set(slot,revision);
  try {
    const result=await api(path);
    if(generation===current && revisions.get(slot)===revision){
      if(apply(result)!==false)render();
      return true;
    }
  } catch(err) {
    if(generation===current && revisions.get(slot)===revision&&fail(err)!==false)render();
  }
  return false;
}
function updateRuns() {
  return load("runs","/api/runs",data=>{
    if(snapshot(data.runs)===snapshot(s.runs))return false;
    s.runs=data.runs;
    return s.route==="history"||s.route==="evaluation"?false:true;
  });
}
function routeFromHash() {
  const name=location.hash.slice(2);
  return routes.some(r=>r[0]===name)?name:"trace";
}
function go(route) {
  if(s.route===route){loadPage();return;}
  location.hash=`#/${route}`;
}
function stopped(renderNow=false) {
  clearTimeout(playbackTimer);
  replaySerial++;
  s.playing=false;
  if(renderNow)render();
}
function switchRoute() {
  const route=routeFromHash();
  if(route===s.route) return;
  if(location.hash==="#content") return;
  stopped();
  s.route=route;
  if(route==="history")rememberHistory();
  render();
  $("content").focus({preventScroll:true});
  window.scrollTo(0,0);
  loadPage();
}
function loadPage() {
  if(s.route==="monitor") {
    clearTimeout(monitorTimer);
    monitor();return;
  }
  clearTimeout(monitorTimer);
  if(s.route==="history"){history();return;}
  if(s.route==="evaluation"){refreshEvaluation();return;}
  if(!s.run)return;
  if(s.route==="trace") traceList();
  if(s.route==="replay") replayFrame();
  if(s.route==="policy"&&s.policy) compare(s.policy);
  if(s.route==="audit") fetchAudit();
}
async function choose(key,route) {
  const serial=++choosing;
  const prior=s.run?.key;
  if(!key){stopRun();sessionStorage.removeItem("agentbox-run-key");render();return;}
  try {
    const run=await api(`/api/runs/${encodeURIComponent(key)}`);
    if(serial!==choosing)return;
    if(prior!==key){
      stopRun();
      s.run=run;
      const remembered=perRun.get(key);
      if(remembered)Object.assign(s,remembered);
      else s.policy=run.policy?structuredClone(run.policy):null;
      if(!s.runs.some(r=>r.key===key))s.runs.unshift(run);
      sessionStorage.setItem("agentbox-run-key",key);
    }
    if(route&&route!==s.route){go(route);}else{render();loadPage();}
  } catch(err) {
    if(serial===choosing){toast(errorText(err));render();}
  }
}
function stopRun() {
  if(s.run)perRun.set(s.run.key,{selected:s.selected,position:s.position,filter:s.filter,search:s.search,offset:s.offset,
    policy:s.policy,policyEvent:s.policyEvent,finding:s.finding,policyOffset:s.policyOffset,auditOffset:s.auditOffset});
  if(perRun.size>20)perRun.delete(perRun.keys().next().value);
  stopped();
  generation++;policySerial++;
  Object.assign(s,{run:null,selected:null,detail:null,timeline:null,filter:"all",search:"",offset:0,
    position:1,replayDetail:null,frames:null,policy:null,simulation:null,policyError:"",
    policyEvent:null,policyOffset:0,audit:null,finding:null,focusFinding:null,auditOffset:0});
}
async function traceList() {
  if(!s.run)return;
  await load("timeline",runRoute(`/events?${query({filter:s.filter,search:s.search,offset:s.offset})}`),data=>{
    s.timeline=data;
    if(s.selected===null&&data.events.length) s.selected=(data.events.find(e=>e.kind==="tool_call"&&e.status==="blocked")??data.events[0]).id;
  });
  if(s.selected!==null&&s.detail?.id!==s.selected) inspect(s.selected);
}
function inspect(index) {
  if(!s.run||index<1||index>s.run.event_count)return;
  s.selected=index;
  load("detail",runRoute(`/event?i=${index}&recorded=1`),data=>{if(s.selected===index)s.detail=data;});
}
function toTrace(index) {
  if(!s.run||!index)return;
  Object.assign(s,{selected:index,filter:"all",search:"",offset:Math.floor((index-1)/100)*100,detail:null});
  go("trace");
}
async function replayFrame() {
  if(!s.run?.event_count)return;
  const index=s.position;
  if(!s.frames?.events.some(e=>e.id===index)) {
    const offset=Math.floor((index-1)/20)*20;
    await load("replay-list",runRoute(`/events?offset=${offset}&limit=20`),data=>{s.frames=data;});
  }
  if(s.position===index) return load("replay-detail",runRoute(`/event?i=${index}&workspace=1`),data=>{s.replayDetail=data;});
}
function seek(index,{slide=false}={}) {
  if(!s.run?.event_count||!Number.isFinite(index))return;
  stopped();
  s.position=Math.min(s.run.event_count,Math.max(1,Math.round(index)));
  if(!slide)render();
  replayFrame();
}
async function play() {
  if(!s.run?.event_count)return;
  if(s.playing){stopped(true);return;}
  if(s.position>=s.run.event_count)s.position=1;
  s.playing=true;
  const serial=++replaySerial;
  await replayFrame();
  schedule(serial);
}
function schedule(serial) {
  if(serial!==replaySerial||s.route!=="replay"||!s.playing)return;
  if(s.position>=s.run.event_count){stopped(true);return;}
  const current=s.replayDetail?.elapsed, following=s.frames?.events.find(x=>x.id===s.position+1)?.elapsed;
  const gap=Number.isFinite(current)&&Number.isFinite(following)?Math.max(45,following-current):380;
  playbackTimer=setTimeout(async()=>{
    if(serial!==replaySerial)return;
    s.position++;
    await replayFrame();
    schedule(serial);
  },(s.compress?Math.min(gap,1800):gap)/s.speed);
}
async function compare(policy,yaml) {
  if(!s.run)return;
  const serial=++policySerial;
  const key=s.run.key;
  try{
    const data=await api("/api/policy/simulate",{body: yaml===undefined?{run:key,policy}:{run:key,yaml}});
    if(serial!==policySerial||s.run?.key!==key)return;
    s.policy=structuredClone(data.policy);
    s.simulation=data;s.policyError="";
    render();
  }catch(err){
    if(serial!==policySerial||s.run?.key!==key)return;
    s.policyError=errorText(err);s.simulation=null;render();
  }
}
function editPolicy(edit) {
  if(!s.policy)return;
  const next=structuredClone(s.policy);
  edit(next);s.policy=next;compare(next);
}
function fetchAudit() {
  if(!s.run)return;
  load("audit",runRoute("/audit"),data=>{
    s.audit=data;
    if(s.focusFinding){
      const index=data.findings.findIndex(f=>f.event===s.focusFinding || (s.detail?.call_id&&f.call_id===s.detail.call_id));
      if(index>=0){s.finding=data.findings[index].id;s.auditOffset=Math.floor(index/40)*40;}
      s.focusFinding=null;
    }
  });
}
async function monitor() {
  if(s.route!=="monitor"||monitorActive)return;
  monitorActive=true;
  const previous=JSON.stringify([s.agents,s.cursor,s.gap,s.liveProblem,s.connection]);
  try{
    const data=await api(`/api/monitor/events?after=${s.cursor}`);
    if(data.newest!==null&&data.newest<s.cursor){s.cursor=0;s.logs=[];s.gap=true;}
    s.agents=data.agents;
    s.gap ||= data.gap||data.events.some(v=>v.kind==="event_gap");
    for(const event of data.events) if(event.cursor>s.cursor){s.cursor=event.cursor;s.logs.push(event);}
    if(s.logs.length>450)s.logs.splice(0,s.logs.length-450);
    s.liveProblem="";monitorRepeat=0;
  }catch(err){
    s.liveProblem=errorText(err);monitorRepeat++;
    if(s.connection!=="Online"&&monitorRepeat>1)s.connection="Reconnecting";
  }
  finally {
    monitorActive=false;
    if(s.route==="monitor"){
      if(previous!==JSON.stringify([s.agents,s.cursor,s.gap,s.liveProblem,s.connection]))render();
      monitorTimer=setTimeout(monitor,monitorRepeat?Math.min(12000,1200*2**monitorRepeat):
        s.agents.some(r=>r.status==="running")?800:1700);
    }
  }
}
function history() {
  if(s.route!=="history")return;
  return load("history",`/api/history?${query({...s.historyFilters,page:s.historyPage,tz:timezone()})}`,
    data=>{
      if(s.route!=="history")return false;
      const changed=s.historyProblem||snapshot(s.history)!==snapshot(data);
      s.history=data;s.historyProblem="";
      return !!changed;
    },err=>{
      const message=errorText(err),changed=s.historyProblem!==message;
      s.historyProblem=message;
      return changed&&s.route==="history";
    });
}
async function refreshEvaluation(force=false) {
  if(s.route!=="evaluation")return;
  let next=null;
  const received=await load("evaluation-catalog",`/api/evaluations${force?"?refresh=1":""}`,data=>{
    if(s.route!=="evaluation")return false;
    const changed=s.evalProblem||snapshot(s.evalCatalog)!==snapshot(data);
    s.evalCatalog=data;s.evalProblem="";
    next=s.evalFollow?(data.latest??data.reports[0]?.id):s.evalRequested;
    if(!data.reports.some(r=>r.id===next))next=data.latest??data.reports[0]?.id;
    if(!next){s.evaluation=null;s.evalSelected=0;}
    return !!changed;
  },err=>{
    const message=errorText(err),changed=s.evalProblem!==message;
    s.evalProblem=message;
    return changed;
  });
  if(received&&next&&next!==s.evaluation?.id&&s.route==="evaluation"){
    const following=s.evalFollow, requested=s.evalRequested;
    await load("evaluation-detail",`/api/evaluations/${encodeURIComponent(next)}`,data=>{
      if(s.route!=="evaluation")return false;
      if(following!==s.evalFollow||(!following&&requested!==s.evalRequested))return false;
      s.evaluation=data;s.evalRequested=data.id;s.evalSelected=0;s.evalExpanded.clear();
    });
  }
}
function evaluationRoute(format) {
  return `/api/evaluations/${s.evaluation.id}/export?${query({format})}`;
}
async function importEvaluation(file) {
  if(!file)return;
  if(file.size>1024*1024){toast("Evaluation report exceeds 1 MiB.");return;}
  try {
    const report=await api("/api/evaluations/import",{raw:file});
    s.evalFollow=false;s.evalRequested=report.id;
    go("evaluation");
    toast("Evaluation snapshot available");
  }catch(err){dialog("Evaluation import failed",empty("Check the results file",errorText(err)));}
}
function exportBlob(blob,filename){
  const url=URL.createObjectURL(blob);
  const a=h("a",{href:url,download:filename});
  document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
async function download(path,filename) {
  try{exportBlob(await api(path,{mode:"blob"}),filename);toast("Download ready");}
  catch(err){toast(`Export failed. ${errorText(err)}`);}
}
async function importTrace(file) {
  if(!file)return;
  if(file.size>8*1024*1024){toast("Trace too large. Select an AgentBox JSON trace under 8 MiB.");return;}
  try{
    const summary=await api("/api/traces/import",{raw:file});
    await updateRuns();
    await choose(summary.key,"trace");
    toast("Trace imported");
  }catch(err){dialog("Trace could not be imported",empty("Check the input file",errorText(err)));}
}

const actions={
  go,run:choose,open:(key,route)=>choose(key,route),inspect,toTrace,seek,play,
  importTrace:()=>$("trace-file").click(),
  importPolicy:()=>$("policy-file").click(),
  raw:async()=>{try{
    const key=s.run.key;
    const raw=await api(runRoute("/raw"));
    dialog("Recorded trace JSON",[code(raw,true),button("DOWNLOAD TRACE",()=>actions.exportTrace(key),{icon:"download"})]);
  }catch(err){toast(errorText(err));}},
  exportTrace:key=>download(`/api/runs/${encodeURIComponent(key)}/raw`,`${key}-trace.json`),
  copy:async (value,subject="Arguments")=>{try{await navigator.clipboard.writeText(value);toast(`${subject} copied`);}
    catch{dialog(`Copy ${subject.toLowerCase()}`,h("textarea",{class:"field",readonly:true,value,"aria-label":subject}));}},
  filter:value=>{s.filter=value;s.offset=0;traceList();},
  search:value=>{s.search=value;s.offset=0;clearTimeout(requestTimer);requestTimer=setTimeout(traceList,200);},
  tracePage:offset=>{s.offset=offset;traceList();},
  jumpReplay:index=>{seek(index);go("replay");},
  speed:value=>{s.speed=Number(value);if(s.playing){stopped();play();}else render();},
  compress:value=>{s.compress=value;render();},
  returnTrace:()=>go("trace"),
  resetPolicy:()=>{if(s.run?.policy){s.policy=structuredClone(s.run.policy);compare(s.policy);}},
  togglePolicy:(list,value,on)=>editPolicy(p=>{
    const o=list==="commands"?p.tools.shell:p.tools,key=list==="commands"?"allowed_commands":list;
    o[key]=on?[...new Set([...o[key],value])]:o[key].filter(x=>x!==value);
  }),
  commands:value=>editPolicy(p=>{p.tools.shell.allowed_commands=value.split(/[,\s]+/).filter(Boolean);}),
  budget:(key,value)=>editPolicy(p=>{p.budget[key]=value===""?null:Number(value);}),
  policySelect:event=>{s.policyEvent=event;render();},
  explorePolicy:event=>{s.policyEvent=event;go("policy");},
  policyPage:offset=>{s.policyOffset=offset;render();},
  normalizedPolicy:()=>dialog("Normalized hypothetical policy",code(s.simulation.policy,true)),
  exportPolicy:()=>exportBlob(new Blob([JSON.stringify(s.simulation.policy,null,2)],{type:"application/json"}),"agentbox-hypothetical-policy.json"),
  pauseMonitor:()=>{s.pausedLogs=s.pausedLogs?null:[...s.logs];render();},
  clearMonitor:()=>{s.logs=[];if(s.pausedLogs)s.pausedLogs=[];render();},
  toggleFollow:()=>{s.follow=!s.follow;render();},
  agent:id=>{s.agent=id;render();},
  liveType:value=>{s.liveType=value;render();},liveStatus:value=>{s.liveStatus=value;render();},
  liveSearch:value=>{s.liveSearch=value;render();},
  historyFilter:(field,value)=>{
    s.historyFilters[field]=value;s.historyPage=0;s.marked.clear();
    rememberHistory();
    clearTimeout(historyTimer);historyTimer=setTimeout(history,180);
  },
  historyPage:offset=>{s.historyPage=Math.floor(offset/20);rememberHistory();history();},
  mark:(id,marked)=>{marked?s.marked.add(id):s.marked.delete(id);rememberHistory();render();},
  refreshHistory:history,
  confirmDelete:()=>{
    const ids=[...s.marked];
    dialog("Delete selected history records",[
      h("p",null,`Delete ${ids.length} saved record(s) from local history? Original trace files stay on disk.`),
      button("DELETE HISTORY RECORDS",async()=>{
        try{await api("/api/history/delete",{body:{ids}});s.marked.clear();$("dialog").close();s.historyPage=0;rememberHistory();
          if(ids.includes(s.run?.key))stopRun();await updateRuns();history();toast("History records removed");}
        catch(err){toast(errorText(err));}
      },{primary:true})," ",button("CANCEL",()=>$("dialog").close())]);
  },
  openAudit:event=>{s.focusFinding=event;go("audit");},
  finding:id=>{s.finding=id;render();},
  auditPage:offset=>{s.auditOffset=offset;render();},
  auditJSON:async()=>{try{dialog("Structured audit report",code(await api(runRoute("/audit?format=json")),true));}
    catch(err){toast(errorText(err));}},
  auditExport:format=>download(runRoute(`/audit?format=${format}`),`${s.run.key}-audit.${format}`),
  refreshEvaluation,
  importEvaluation:()=>$("evaluation-file").click(),
  evaluationReport:id=>{s.evalFollow=!id;s.evalRequested=id;refreshEvaluation();},
  evaluationFilter:(field,value)=>{s.evalFilters[field]=value;render();},
  evaluationSelect:index=>{s.evalSelected=index;render();},
  evaluationExpand:(index,open)=>{open?s.evalExpanded.add(index):s.evalExpanded.delete(index);},
  evaluationJSON:async()=>{
    try{dialog("Original evaluation JSON",[code(await api(evaluationRoute("json"),{mode:"text"})),
      button("DOWNLOAD ORIGINAL",()=>actions.evaluationExport("json"),{icon:"download"})]);}
    catch(err){toast(errorText(err));}
  },
  evaluationExport:format=>download(evaluationRoute(format),`${s.evaluation.id}-report.${format}`),
  evaluationDownloads:()=>dialog("Export evaluation report",[
    h("p",null,"Exports include recorded evidence. Review the report before sharing."),
    h("div",{class:"actions-block"},["json","md","html"].map(format=>button(format.toUpperCase(),
      ()=>actions.evaluationExport(format),{icon:"download"})),
    button("PRINT / PDF",()=>{
      $("dialog").close();
      const printable=printableEvaluation(s.evaluation);
      document.body.append(printable);
      try{window.print();}finally{printable.remove();}
    },{icon:"download"}))
  ])
};

for(const [id,name,glyph] of routes) $("nav").append(h("a",{href:`#/${id}`},icon(glyph),name));
$("trace-file").addEventListener("change",e=>{const file=e.target.files[0];e.target.value="";importTrace(file);});
$("evaluation-file").addEventListener("change",e=>{const file=e.target.files[0];e.target.value="";importEvaluation(file);});
$("timezone").value=timezonePreference();
$("timezone").addEventListener("change",e=>{setTimezone(e.target.value);render();if(s.route==="history")history();});
$("policy-file").addEventListener("change",async e=>{
  const file=e.target.files[0];e.target.value="";
  if(!file)return;
  if(file.size>64*1024){toast("Policy file is too large. Select a YAML or JSON file under 64 KiB.");return;}
  await compare(null,await file.text());
});
$("about").addEventListener("click",()=>dialog("About the AgentBox console",[
  h("p",null,"Inspect trace evidence, replay recorded sequences, compare hypothetical policies, observe AgentBox operations and export audits."),
  h("p",null,"The console runs locally. Terminal history is opt-in with AGENTBOX_RECORD=1."),
  code("./agentbox run --task task.json --policy policy.yaml --out trace.json")]));
window.addEventListener("hashchange",switchRoute);
document.addEventListener("keydown",event=>{
  if(s.route!=="replay"||$("dialog").open||event.target.closest("input,select,textarea,button,a,summary,[contenteditable]"))return;
  const commands={" ":play,ArrowLeft:()=>seek(s.position-1),ArrowRight:()=>seek(s.position+1),Home:()=>seek(1),End:()=>seek(s.run?.event_count)};
  if(commands[event.key]){event.preventDefault();commands[event.key]();}
});
window.addEventListener("beforeunload",()=>{stopped();clearTimeout(monitorTimer);});

async function start() {
  s.route=routeFromHash();if(s.route==="history")restoreHistory();render();
  try{
    await session();
    await updateRuns();
    const previous=sessionStorage.getItem("agentbox-run-key");
    const selected=s.runs.find(x=>x.key===previous)||s.runs[0];
    if(selected)await choose(selected.key);
    else{render();loadPage();}
  }catch(err){s.connection="Disconnected";render();toast(errorText(err));}
}
start();
setInterval(async()=>{
  if(s.route==="monitor")return;
  try{
    const offline=s.connection!=="Online";
    if(offline)s.connection="Reconnecting";
    await session();
    if(offline){await updateRuns();render();loadPage();}
  }catch{s.connection="Disconnected";render();}
},12000);
setInterval(()=>{
  if(s.route==="history")history();
  if(s.route==="evaluation")refreshEvaluation();
},2500);
