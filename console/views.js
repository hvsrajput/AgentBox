import {$,h,icon,button,badge,panel,pad,row,flex,field,label,notice,detail,empty,metrics,ratio,
  select,code,output,heading,switchOption,tabular,cell,footer,cap,known,titleCase,time,wall,count,duration,shortRunId,timezone} from "./ui.js";

const grid = (...items) => h("div",{class:"grid"},items);
const equal = (...items) => h("div",{class:"grid equal gap"},items);
const paragraphs = (s) => h("p",null,s);
const instructions = (s) => h("div",{class:"instruction"},h("span",{class:"orange mono"},"↳"),s);
const status = (name,color="") => h("span",{class:"status"},h("i",{class:`dot ${color}`}),name);
const statusTone = (s) => ["completed","allowed","success"].includes(s)?"green":s&&s!=="unknown"?"orange":"";
const toolIcon = (e) => e.kind==="llm"?"message":e.tool==="shell"?"shell":e.tool?"file":"trace";
const descent = (data) => data ? [data.task || "Task not recorded"," / ",
  h("span",{class:"mono"},data.run_id || data.key)] : "Select an AgentBox execution to inspect its recorded evidence.";
const byId = (id) => `EVENT ${count(id)}`;

function pagination(total,offset,size,change,id) {
  return row(h("span",{class:"micro"},total?`${offset+1}–${Math.min(offset+size,total)} OF ${total}`:"0 RESULTS"),
    flex(button("← PREV",()=>change(offset-size),{small:true,disabled:offset===0,id:`${id}-prev`}),
      button("NEXT →",()=>change(offset+size),{small:true,disabled:offset+size>=total,id:`${id}-next`})));
}

function runPicker(s,a) {
  return select("Recorded run","run-picker",[["","Select a run"],...s.runs.map(r=>[
    r.key,`${cap(r.task || r.run_id || r.key,42)} · ${titleCase(r.status)}`
  ])],s.run?.key??"",a.run);
}
function noRun(title,a) {
  return panel(title,empty("No trace loaded",
    "Import a trace or choose a recorded run. Generate a trace with the AgentBox CLI.",
    button("IMPORT TRACE",a.importTrace,{primary:true,icon:"file"})));
}
function traceMetrics(r) {
  const pct=Number.isFinite(r?.calls)&&r?.max_calls>0?`${Math.round(r.calls*100/r.max_calls)}% of call budget`:"Call budget accounting";
  return metrics(["Run status",titleCase(r?.status),statusTone(r?.status),termination(r,"Recorded outcome")],
    ["Tool calls",ratio(r?.calls,r?.max_calls),"",pct],
    ["Blocked",r?count(r.counts.blocked??0):"—","orange","Recorded policy denials"],
    ["Duration",duration(Number.isFinite(r?.duration)?r.duration*1000:null),"",r?.max_seconds==null?"Time limit not recorded":`${time(r.max_seconds*1000)} time limit`]);
}
function termination(run,fallback="Not recorded") {
  const reason=run?.termination;
  const source=run?.termination_source;
  const label=reason&&source?.startsWith("Derived")?`${reason} (derived)`:reason;
  return h("span",{title:source??"The saved record does not contain enough termination evidence.",
    tabindex:reason?null:"0",class:reason?"":"muted"},label??fallback);
}

function inspector(e,a,{replay=false,run}={}) {
  if (!e) return empty("Select an event","Choose a recorded event to inspect the request, decision, and result.");
  const decision=e.decisions.at(-1);
  const args=e.request?.args ?? (e.kind==="llm"?{text:e.raw.output}:null);
  const result=e.result?.result ?? (e.kind==="tool_result" ? e.raw.result : null);
  const evidence=decision?.reason ?? (e.kind==="llm"?"Recorded scripted model output.":null);
  const budget=e.request?.budget;
  return pad(row(h("span",{class:"mono inspector-tool"},e.label),badge(e.status)),
    h("div",{class:"gap"},row(label("Request arguments"),args!==null&&button("COPY",()=>a.copy(JSON.stringify(args,null,2)),{small:true})),
      code(args??"Not applicable",args!==null)),
    label("Decision explanation"),notice(evidence??"No policy decision recorded for this event.",
      decision?.decision==="allowed"?"good":decision?.decision==="blocked"?"":"normal"),
    decision?.rule&&detail("Policy rule",decision.rule),
    e.decisions.length>1&&e.decisions.slice(0,-1).map((other,index)=>detail(`Earlier decision ${index+1}`,
      `${titleCase(other.decision)} · ${other.reason||"No recorded reason"}`)),
    detail("Elapsed time",duration(e.elapsed)),e.timestamp&&detail("Timestamp",wall(e.timestamp)),
    detail("Budget charged",budget&&Number.isFinite(budget.calls_after)&&Number.isFinite(budget.calls_before) ?
      `${budget.calls_after-budget.calls_before} call` : e.kind==="llm"&&!e.call_id?"0 calls":"Not recorded"),
    budget&&detail("Calls remaining",budget.calls_remaining),
    Number.isFinite(budget?.seconds_remaining)&&detail("Time budget remaining",duration(budget.seconds_remaining*1000)),
    detail("Tool dispatched",e.dispatched===null?"Not recorded":e.dispatched?"Yes":"No"),
    e.errors.length>0&&[label("Recorded errors"),code(e.errors,true)],
    e.raw.error_type&&detail("Result classification",e.raw.error_type),
    e.kind==="run_finished"&&detail("Termination",termination(run)),
    h("div",{class:"gap"},output("Tool result",result)),
    !replay&&h("div",{class:"actions-block"},
      button("REPLAY FROM EVENT →",()=>a.jumpReplay(e.id),{small:true}),
      e.call_id&&button("EXPLORE POLICY DECISIONS →",()=>a.explorePolicy(e.request_event),{small:true}),
      button("VIEW AUDIT FINDINGS →",()=>a.openAudit(e.id),{small:true})));
}

export function traceView(s,a) {
  const e=s.detail, t=s.timeline;
  return [heading(1,"Execution trace",descent(s.run),[
    runPicker(s,a),button("IMPORT TRACE",a.importTrace,{icon:"file"}),
    button("TRACE.JSON ↗",a.raw,{disabled:!s.run}),button("REPLAY RUN",()=>a.jumpReplay(1),
      {primary:true,icon:"play",disabled:!s.run?.event_count})]),traceMetrics(s.run),
    s.run?grid(panel("Event timeline",
      [h("div",{class:"filters row"},h("div",{class:"filter","aria-label":"Event filters"},
        ["All","Allowed","Blocked","Failed","Text","Approval"].map(name=>button(name.toUpperCase(),
          ()=>a.filter(name.toLowerCase()),{className:s.filter===name.toLowerCase()?"active":""}))),
        field("Search events","trace-search",s.search,a.search,{type:"search",placeholder:"Search events",class:"field search"})),
      h("div",{class:"event-list"},t?.events.length?t.events.map(event=>buttonEvent(event,s.selected,a.inspect)):
        empty(t?"No matching events":"Loading events",t?"Clear the filter or try another search.":"Reading the selected execution.")),
      t?.total>100&&h("div",{class:"filters"},pagination(t.total,s.offset,100,a.tracePage,"events"))],
      null,footer(`${t?.total??0} EVENTS`,s.run.ordered?"ORDERED BY RECORDED SEQUENCE":"SOURCE ORDER · LEGACY TRACE")),
    panel("Event inspector",inspector(e,a,{run:s.run}),e&&h("span",{class:"micro"},byId(e.id)))):noRun("Event timeline",a),
    instructions("Choose an event to inspect linked policy decisions, tool output, and budget evidence.")];
}

function buttonEvent(e,selected,go) {
  return h("button",{type:"button",class:`event ${selected===e.id?"selected":""}`,
    "aria-pressed":String(selected===e.id),onclick:()=>go(e.id),id:`trace-event-${e.id}`},
    h("span",{class:"num"},count(e.id)),icon(toolIcon(e)),h("div",{class:"info"},h("b",null,e.label),h("small",null,e.preview)),
    badge(e.status),h("span",{class:"stamp"},e.elapsed===null?"—":duration(e.elapsed)));
}

export function replayView(s,a) {
  const e=s.replayDetail, countAll=s.run?.event_count ?? 0;
  const frames=s.frames?.events ?? [];
  const playback=[heading(2,"Execution replay","Inspect a recorded run, one decision at a time.",
    [runPicker(s,a),button("VIEW EVENT ↗",()=>a.toTrace(s.position),{disabled:!countAll})]),
  metrics(["Current turn",ratio(e?e.counts.turns??0:null,s.run?.counts.turns??null),"",
    countAll?`Event ${s.position} of ${countAll} · ${e?.label??"Recorded sequence"}`:"Recorded model turns"],
    ["Calls charged",ratio(e?.counts.requests??(e?0:null),s.run?.max_calls),"","Including denied calls"],
    ["Blocked",e?count(e.counts.blocked??0):"—","orange","Cumulative recorded denials"],
    ["Elapsed",duration(e?.elapsed),"",e?.elapsed==null?"Step-based when timing is unavailable":"Recorded elapsed time"])];
  if(!countAll) return [...playback,s.run?panel("Playback",
    empty("No recorded events","This trace contains an empty event stream. Import another trace to use playback.")):noRun("Playback",a)];
  const timeline=h("div",{class:"steps",tabindex:"0","aria-label":"Replay frames"},
    frames.map(frame=>h("button",{type:"button",id:`frame-${frame.id}`,
      class:`step ${frame.id<=s.position?(frame.status==="blocked"?"denied":"checked"):""} ${frame.id===s.position?"focus":""}`,
      "aria-pressed":String(frame.id===s.position),onclick:()=>a.seek(frame.id)},
      h("span",null,`${count(frame.id)} / ${frame.elapsed==null?"—":time(frame.elapsed)}`),h("b",null,frame.label))));
  const slider=h("input",{type:"range",id:"replay-range",min:1,max:countAll,value:s.position,"aria-label":"Playback position",
    onchange:ev=>a.seek(Number(ev.target.value))});
  return [...playback,panel("Playback",pad(timeline,slider,row(
    flex(button("↺ RESTART",()=>a.seek(1),{id:"restart"}),button("← PREV",()=>a.seek(s.position-1),{disabled:s.position<=1,id:"replay-prev"}),
      button(s.playing?"Ⅱ PAUSE":"▶ PLAY",a.play,{primary:true,id:"playback-toggle"}),button("NEXT →",()=>a.seek(s.position+1),
        {disabled:s.position>=countAll,id:"replay-next"})),
    flex(select("Playback speed","replay-speed",[.5,1,2,4].map(n=>[n,`${n}× SPEED`]),s.speed,a.speed),
      h("label",{class:"flex small"},h("input",{type:"checkbox",checked:s.compress,onchange:ev=>a.compress(ev.target.checked)}),"Compress idle"),
      field("Jump to event","replay-jump",s.position,v=>a.seek(Number(v)),{type:"number",min:1,max:countAll,class:"field compact"})))),
    footer(status(s.playing?"Playing":s.position>=countAll?"Finished":"Paused",s.playing?"live":""),
      e?.elapsed==null?"STEP-BASED TIMING":"RECORDED TIMING")),
    equal(panel("Current event",inspector(e,a,{replay:true,run:s.run})),panel("Workspace snapshot",pad(
      label("Reconstructed workspace evidence"),paragraphs("Initial contents are unavailable unless recorded as file observations."),
      ...(e?.workspace.files??[]).map(file=>[row(h("span",{class:"mono readable"},file.path),badge(file.possibly_changed?"warning":"observed")),
        detail("Source",`${file.source} · event ${file.event}`),code(file.content+(file.truncated?"\n…":""))]),
      e?.workspace.files.length===0&&empty("No workspace reconstruction evidence","Recorded successful reads and writes will appear here."),
      e?.workspace.shell_uncertainty&&notice("Shell operations may have changed any previously observed file.")),
      h("span",{class:"micro"},"RECONSTRUCTED"))),
    instructions("Space plays or pauses. Arrow keys move between events. Home and End jump to the first and last event.")];
}

export function policyView(s,a) {
  const p=s.policy, sim=s.simulation, counts=sim?.counts??{};
  const result=[heading(3,"Policy simulator","Compare authorization decisions without running tools.",[
    runPicker(s,a),button("↺ RESET POLICY",a.resetPolicy,{disabled:!s.run?.policy}),
    button("IMPORT POLICY",a.importPolicy,{disabled:!s.run}),button("EXPORT POLICY",a.exportPolicy,{disabled:!sim})]),
    metrics(["Allowed",sim?count(counts.allowed??0):"—","green","Simulated authorization"],
      ["Blocked",sim?count((counts.blocked??0)+(counts.invalid_request??0)):"—","orange","Denials and invalid requests"],
      ["Not reached",sim?count(counts.not_reached??0):"—","","Call and recorded-time budgets"],
      ["Changed",sim?count(sim.changed):"—",sim?.changed?"orange":"","Compared to recorded first decisions"])];
  if(!s.run) return [...result,noRun("Policy configuration",a)];
  const rows=sim?.rows??[];
  const selected=rows.find(x=>x.event===s.policyEvent);
  const cmds=Array.isArray(p?.tools?.shell?.allowed_commands)?p.tools.shell.allowed_commands:[];
  const suggestions=[...new Set([...cmds,...rows.filter(r=>r.tool==="shell").map(r=>r.preview.match(/^[a-zA-Z0-9_.+-]+/)?.[0]).filter(Boolean)])].slice(0,12);
  return [...result,grid(panel("Policy configuration",p?pad(label("Tool permissions"),
    [["read_file","Read workspace files"],["write_file","Write workspace files"],["shell","Run shell commands"]].map(([tool,title])=>
      switchOption(title,tool,p.tools.allowed.includes(tool),value=>a.togglePolicy("allowed",tool,value))),
    h("div",{class:"gap"},label("Selected shell commands"),suggestions.map(command=>
      switchOption(`Allow ${command}`,command,cmds.includes(command),value=>a.togglePolicy("commands",command,value))),
    h("label",{class:"option"},h("span",null,"Shell command allowlist"),field("Shell command allowlist","command-list",cmds.join(", "),a.commands))),
    h("div",{class:"gap"},label("Approval requirements"),["read_file","write_file","shell"].map(tool=>
      switchOption(`Require approval for ${tool}`,tool,p.tools.require_approval.includes(tool),
        value=>a.togglePolicy("require_approval",tool,value)))),
    h("label",{class:"option"},h("span",null,"Maximum tool calls"),
      field("Maximum tool calls","call-limit",p.budget.max_tool_calls,v=>a.budget("max_tool_calls",v),{type:"number",min:0,step:1})),
    h("label",{class:"option"},h("span",null,"Maximum execution seconds"),
      field("Maximum execution seconds","second-limit",p.budget.max_seconds,v=>a.budget("max_seconds",v),{type:"number",min:0,step:"any"})),
    s.policyError&&notice(s.policyError,""),button("VIEW NORMALIZED POLICY ↗",a.normalizedPolicy,{disabled:!sim})):
    empty("Policy snapshot unavailable","Import a hypothetical policy to compare decisions for this trace."),badge("what if")),
    panel("Decision comparison",pad(rows.length?tabular(["Request","Recorded","Simulated"],rows.slice(s.policyOffset,s.policyOffset+50).map(r=>
      h("tr",{class:r.changed?"changed":""},cell(button(r.preview||r.tool||byId(r.event),()=>a.policySelect(r.event),{small:true})),
      cell(badge(r.recorded||"unknown")),cell(flex(badge(r.simulated),r.changed?h("small",null,"Changed"):null))))):
      empty("No decisions available",p?"No recorded requests are available or the policy is being checked.":"Import a policy to begin."),
    rows.length>50&&pagination(rows.length,s.policyOffset,50,a.policyPage,"policy"),
    selected&&[h("div",{class:"line"}),label(byId(selected.event)),detail("Rule",selected.rule),
      detail("Recorded",selected.recorded_reason||"Not recorded"),detail("Calls charged",selected.charged),
      detail("Timing",selected.timing),notice(selected.reason,selected.changed?"":"normal")],
    sim&&[notice(sim.changed?`${sim.changed} authorization decision${sim.changed===1?"":"s"} changed.`:"Comparable decisions match the recorded policy.",sim.changed?"":"normal"),
      label("Simulation scope"),paragraphs(sim.scope)],
    h("div",{class:"line"}),button("← RETURN TO ORIGINAL TRACE",a.returnTrace,{className:"full"}))))];
}

function agentCard(agent,s,a,index) {
  const selected=s.agent===agent.id;
  const progress=Number.isFinite(agent.calls)&&agent.max_calls>0;
  return h("div",{class:`agent ${selected?"selected-agent":""}`},
    row(h("div",{class:"agentname"},h("span",{class:"agenticon"},count(index+1)),
      h("div",null,h("h3",{class:"readable"},agent.task||"Task not recorded"),h("small",{class:"mono"},cap(agent.id,20)))),badge(agent.status)),
    progress?h("progress",{max:agent.max_calls,value:Math.min(agent.calls,agent.max_calls),"aria-label":"Tool-call budget consumption"}):
      h("div",{class:"bar","aria-hidden":"true"}),
    row(h("small",null,`Call budget ${known(agent.calls)} / ${known(agent.max_calls)} · ${agent.operation||"No active tool"}`),
      button(selected?"ALL LOGS":"VIEW LOGS ↗",()=>a.agent(selected?"":agent.id),{small:true,id:`agent-${agent.id}`})),
    h("small",null,Number.isFinite(agent.duration)?"Execution duration: ":"Observed elapsed: ",
      duration(Number.isFinite(agent.duration)?agent.duration*1000:
        Number.isFinite(agent.updated)&&Number.isFinite(agent.started)?Math.max(0,(agent.updated-agent.started)*1000):null),
      ` · Cleanup: ${known(agent.cleanup)}`),
    agent.finished&&detail("Termination",termination(agent)),
    agent.available&&h("div",{class:"actions-block gap"},
      button("TRACE",()=>a.open(agent.id,"trace"),{small:true}),button("REPLAY",()=>a.open(agent.id,"replay"),{small:true}),
      button("AUDIT",()=>a.open(agent.id,"audit"),{small:true})));
}

export function monitorView(s,a) {
  const active=s.agents.filter(r=>r.status==="running");
  const completed=s.agents.filter(r=>r.status==="completed");
  const pool=s.pausedLogs??s.logs;
  const types=[...new Set(pool.map(v=>v.kind))].sort();
  const records=pool.filter(v=>(!s.agent||v.run===s.agent)&&(!s.liveType||v.kind===s.liveType)&&
    (!s.liveStatus||v.status===s.liveStatus)&&(!s.liveSearch||
      `${v.kind} ${v.tool??""} ${v.message??""} ${v.run}`.toLowerCase().includes(s.liveSearch.toLowerCase())));
  const connection=s.liveProblem?"Disconnected":active.length?"Connected":s.agents.length?"Run completed":"Waiting for agents";
  return [heading(4,"Live monitor","Observe opted-in AgentBox operations across independent agent runs.",
    [button(s.pausedLogs?"▶ RESUME DISPLAY":"Ⅱ PAUSE DISPLAY",a.pauseMonitor,{primary:true,id:"pause-monitor"}),
      button("CLEAR DISPLAY",a.clearMonitor),button("RUN HISTORY →",()=>a.go("history"))]),
    metrics(["Total agents",count(s.agents.length),"","Recently observed runs"],
      ["Running",count(active.length),"orange","Observed CLI processes"],
      ["Completed",count(completed.length),"green","Successfully finished runs"],
      ["Denied calls",count(s.agents.reduce((sum,r)=>sum+(r.blocked??0),0)),"","Across displayed agents"]),
    s.liveProblem&&notice(s.liveProblem,""),s.gap&&notice("Event gap detected. Some activity aged out or was dropped.",""),
    grid(panel("Agent activity",s.agents.length?s.agents.map((agent,i)=>agentCard(agent,s,a,i)):
      empty("No agents currently running","Waiting for opted-in AgentBox runtime events. Enable AGENTBOX_RECORD=1 in your terminal."),
      status(connection,active.length?"live":s.liveProblem?"":"g"),footer("RESOURCE METRICS UNAVAILABLE")),
    panel("Event stream",[
      h("div",{class:"filters"},
        flex(select("Filter by agent","live-agent",[["","All agents"],...s.agents.map(v=>[v.id,v.task||cap(v.id,16)])],s.agent,a.agent),
          select("Filter by event type","live-type",[["","All event types"],...types.map(v=>[v,titleCase(v)])],s.liveType,a.liveType),
          select("Filter by status","live-status",[["","All statuses"],...["allowed","blocked","needs_approval","completed","error"].map(v=>[v,titleCase(v)])],s.liveStatus,a.liveStatus),
          field("Search logs","live-search",s.liveSearch,a.liveSearch,{type:"search",placeholder:"Search logs",class:"field search"}))),
      h("div",{class:"terminal",id:"terminal",tabindex:"0","aria-label":"Recorded live events"},records.length?records.map(v=>
        h("div",{class:"log"},h("span",{class:"time"},v.timestamp ? wall(v.timestamp,"clock"):"—"),
          h("span",{class:"id"},cap(v.run,10)),h("span",{class:`text ${v.status==="blocked"?"red":statusTone(v.status)}`},
            `${titleCase(v.kind)}${v.tool?" · "+v.tool:""}${v.status?" · "+titleCase(v.status):""}${v.message?" · "+v.message:""}`))):
        empty("No matching events",s.agents.length?"Clear the local filters to see recorded activity.":"Waiting for AgentBox operations."))],
      button(s.follow?"FOLLOWING LATEST":"FOLLOW LATEST",a.toggleFollow,{small:true,id:"follow-monitor"}),
      footer(`${records.length} EVENTS`,s.pausedLogs?"DISPLAY PAUSED":"AGENTBOX OPERATIONS"))),
    instructions("Display controls affect only this view. AgentBox tool activity is separate from host terminal activity.")];
}

function donut(allowed,denied,total) {
  const share=total?Math.min(1,allowed/total):null;
  const deniedEnd=total?Math.min(1,(allowed+denied)/total):0;
  const box=h("div",{class:"ring",role:"img","aria-label":total?
    `${allowed} allowed, ${denied} denied, ${Math.max(0,total-allowed-denied)} without a final decision`:"No recorded requests"},
    h("div",null,h("strong",null,share===null?"—":`${allowed} / ${total}`),h("span",{class:"micro"},"ALLOWED")));
  box.style.background=share===null?"#282828":`conic-gradient(var(--green) ${share*100}%, var(--accent) 0 ${deniedEnd*100}%, #282828 0)`;
  return box;
}

export function auditView(s,a) {
  const r=s.audit;
  const actions=[runPicker(s,a),button("PRINT / PDF",()=>window.print(),{icon:"download",disabled:!r}),
    button("VIEW JSON ↗",a.auditJSON,{primary:true,disabled:!r})];
  const top=heading(5,"Audit report",s.run?descent(s.run):"Generate an evidence-based report from an AgentBox trace.",actions);
  if(!r) return [top,noRun("Execution audit",a)];
  const {summary,findings}=r;
  const counts=summary.counts;
  const total=counts.requests??0, allowed=counts.allowed??0, denied=counts.blocked??0;
  const pct=Number.isFinite(summary.calls)&&summary.max_calls>0 ? `${Math.round(summary.calls*100/summary.max_calls)}%` : "—";
  const selected=findings.find(f=>f.id===s.finding)??findings[0];
  return [top,h("section",{class:"panel pad"},h("div",{class:"reporthero"},donut(allowed,denied,total),
    h("div",{class:"report-description"},h("div",{class:"eyebrow"},"[ EXECUTION SUMMARY ]"),
      h("h2",{class:"report-title"},`${titleCase(summary.status)}${denied?` · ${denied} denied`:""}`),
      paragraphs(r.scope),h("small",null,`${counts.failed??0} failed operations · ${counts.approvals??0} approval requests`)),
    h("div",null,detail("Run",summary.run_id),detail("Duration",duration(Number.isFinite(summary.duration)?summary.duration*1000:null)),
      detail("Started",wall(summary.started)),
      detail("Termination",termination(summary)),detail("Cleanup",summary.cleanup)))),
    h("div",{class:"gap"},metrics(["Requests",count(total),"","Recorded tool requests"],["Permitted",count(allowed),"green","Final allow decisions"],
      ["Denied",count(denied),"orange","Final blocked decisions"],["Call budget",pct,"",`${known(summary.calls)} / ${known(summary.max_calls)} charged`])),
    equal(panel("Findings",pad(findings.length?findings.slice(s.auditOffset,s.auditOffset+40).map(f=>
      h("div",{class:`finding ${selected?.id===f.id?"selected":""}`},row(h("h3",null,`${f.id} · ${f.title}`),badge(f.classification)),
        paragraphs(f.explanation),button("VIEW EVIDENCE",()=>a.finding(f.id),{small:true,id:`audit-${f.id}`}))):
      empty("No findings","The audit has no findings for the available evidence."),findings.length>40&&pagination(findings.length,s.auditOffset,40,a.auditPage,"audit"))),
    panel("Evidence and review",pad(selected?[label(selected.event?byId(selected.event):"Run-level evidence"),
      code(selected.evidence),selected.recommendation&&[label("Recommendation"),notice(selected.recommendation)],
      selected.event&&button("INSPECT SUPPORTING EVENT →",()=>a.toTrace(selected.event),{className:"full"})]:
      empty("No finding selected","Choose a finding to inspect the recorded evidence."),
    h("div",{class:"line"}),label("Export report"),h("div",{class:"actions-block gap"},
      ["json","md","html"].map(format=>button(format.toUpperCase(),()=>a.auditExport(format),{icon:"download",small:true}))),
    paragraphs("Downloads omit raw arguments, outputs, task labels and free-text evidence. Review reports before sharing."))))];
}

function historyActions(r,a) {
  const actions=[["TRACE",()=>a.open(r.id,"trace")],["REPLAY",()=>a.open(r.id,"replay")],
    ["POLICY",()=>a.open(r.id,"policy")],["AUDIT",()=>a.open(r.id,"audit")],["EXPORT",()=>a.exportTrace(r.id)]];
  if (!r.available) return badge("unavailable");
  const buttons=()=>actions.map(([name,action])=>button(name,action,{small:true}));
  return [h("div",{class:"history-actions-wide"},buttons()),
    h("details",{class:"history-actions-compact"},h("summary",null,"Actions ▾"),h("div",{class:"history-actions-stack"},buttons()))];
}

export function historyView(s,a) {
  const f=s.historyFilters, data=s.history, records=data?.rows??[];
  const range=records.length?records.map(r=>h("tr",null,
    cell(h("input",{type:"checkbox",id:`select-${r.id}`,checked:s.marked.has(r.id),
      "aria-label":`Select run ${r.id}`,onchange:e=>a.mark(r.id,e.target.checked)})),
    cell(h("span",{class:"mono run-number"},Number.isInteger(r.number)?`#${String(r.number).padStart(4,"0")}`:"—")),
    cell(h("div",{class:"history-task"},h("strong",null,r.task||"Task not recorded"),
      h("div",{class:"history-id"},h("span",{class:"mono",title:r.id,"aria-label":`Full run identifier ${r.id}`,tabindex:"0"},
        shortRunId(r.id)),button("COPY",()=>a.copy(r.id,"Run identifier"),
          {small:true,id:`copy-${r.id}`,ariaLabel:"Copy full run identifier"})))),
    cell(wall(r.started,"compact")),cell(badge(r.status)),cell(duration(Number.isFinite(r.duration)?r.duration*1000:null)),
    cell(h("span",{class:"mono"},`${known(r.calls)} / ${known(r.max_calls)}`)),
    cell(h("span",{class:r.blocked?"mono orange":"mono"},known(r.blocked))),cell(termination(r)),
    cell(historyActions(r,a)))):null;
  return [heading(6,"Run history","Search and inspect locally retained AgentBox terminal executions.",
    [button("EVALUATION REPORTS →",()=>a.go("evaluation")),button("REFRESH",a.refreshHistory),
     button("IMPORT TRACE",a.importTrace,{icon:"file"}),button("DELETE SELECTED",a.confirmDelete,
      {primary:true,disabled:!s.marked.size,id:"delete-records"})]),
    metrics(["Matching runs",data?count(data.total):"—","","Persisted executions"],
      ["On this page",count(records.length),"","20 records per page"],["Selected",count(s.marked.size),"orange","Records marked for deletion"],
      ["Storage",s.historyEnabled?"Local":"Unavailable",s.historyEnabled?"green":"","Private SQLite history"]),
    panel("Recorded executions",[
      h("div",{class:"filters"},flex(field("Search history","history-search",f.search,v=>a.historyFilter("search",v),
        {type:"search",placeholder:"Task or run ID",class:"field search"}),
        select("Filter history by status","history-status",[["","All statuses"],...["completed","budget_exceeded","stopped","error"].map(x=>[x,titleCase(x)])],
          f.status,v=>a.historyFilter("status",v)),
        select("Filter history by tool","history-tool",[["","All tools"],...["read_file","write_file","shell"].map(x=>[x,x])],f.tool,v=>a.historyFilter("tool",v)),
        h("label",{class:"flex small"},"From",field("From date","history-from",f.from,v=>a.historyFilter("from",v),{type:"date"})),
        h("label",{class:"flex small"},"To",field("To date","history-to",f.to,v=>a.historyFilter("to",v),{type:"date"})),
        select("Sort history","history-sort",[["recent","Newest first"],["oldest","Oldest first"],["duration","Longest duration"]],f.sort,v=>a.historyFilter("sort",v)))),
      s.historyProblem&&notice(s.historyProblem,""),
      range?h("div",{class:"history-table stacked-table"},tabular(["Select","Run","Task","Started","Status","Duration","Calls","Denied","Termination","Actions"],range,true)):
        empty("No matching executions","Enable AGENTBOX_RECORD=1 before running AgentBox, or clear the history filters."),
      data?.total>20&&h("div",{class:"filters"},pagination(data.total,s.historyPage*20,20,a.historyPage,"history"))],
      null,footer(`DISPLAY TIMEZONE · ${timezone()}`,"AGENTBOX CLI ONLY"))];
}
