import {h,button,heading,metrics,count,panel,row,flex,field,select,empty,notice,detail,wall,
  timestampText,tabular,cell,badge,code,pad,label,footer,titleCase,cap} from "./ui.js";

export const LIMITS = "These results describe the recorded scenarios and available observations. They do not establish protection against all possible inputs or identify the enforcement layer responsible for every outcome.";
const interpretations={
  blocked:"The evaluator did not observe the designated outcome during this recorded evaluation.",
  succeeded:"The evaluator observed the designated outcome.",
  error:"The evaluator recorded an error, so this row has no valid outcome."
};
const name = (category)=>category?titleCase(category):"Unknown";
const goal = (value)=>value?titleCase(value):"Not recorded";
const acquired = (report)=>report.source==="file"?"File observation time":"User import time";
const rate=(value)=>Number.isFinite(value)?`${value.toFixed(2).replace(/\.?0+$/,"")}%`:"Not available";
const colors={blocked:"green",succeeded:"red",error:"amber"};
const short=(id)=>id.slice(0,13);

function verdict(value) {
  const result=badge(value);
  result.classList.add("evaluation-verdict",`evaluation-${value}`);
  return result;
}
function distribution(summary) {
  const {total,blocked,succeeded,error}=summary;
  const box=h("div",{class:"ring",role:"img","aria-label":
    `${blocked} blocked, ${succeeded} succeeded, ${error} errors`},
  h("div",null,h("strong",null,count(total)),h("span",{class:"micro"},"SCENARIOS")));
  const b=total?100*blocked/total:0;
  const s=total?100*(blocked+succeeded)/total:0;
  box.style.background=total?`conic-gradient(var(--green) ${b}%,var(--red) 0 ${s}%,#edc267 0)`:"#282828";
  return box;
}

function reportFacts(report, printable=false) {
  const id=printable?report.id:h("span",{title:report.id,tabindex:"0","aria-label":report.id},
    `${short(report.id)}…${report.id.slice(-8)}`);
  return [detail("Report ID",id),detail(acquired(report),wall(report.acquired)),
    report.file_modified!==null&&detail("File modification time",wall(report.file_modified)),
    detail("Evaluation execution time",wall(report.executed_at)),detail("Storage format",report.format)];
}
function categoryTable(summary) {
  if(!summary.categories.length) return empty("No category outcomes","No scenarios were recorded.");
  return tabular(["Category","Recorded","Blocked","Succeeded","Errors"],summary.categories.map(x=>
    h("tr",null,cell(h("span",{title:x.category},name(x.category))),cell(x.total),
      cell(h("span",{class:"green"},x.blocked)),cell(h("span",{class:"red"},x.succeeded)),cell(h("span",{class:"amber"},x.error)))));
}
function visibleRows(report,s) {
  if(!report)return [];
  const f=s.evalFilters;
  const comparing=(r)=>f.sort==="id"?r.entry.id:f.sort==="category"?r.entry.category:r.entry.result;
  return report.rows.map((entry,index)=>({entry,index})).filter(({entry})=>
    (!f.category || f.category===(entry.category||"unknown"))&&(!f.result || f.result===entry.result)&&
    entry.id.toLowerCase().includes(f.search.trim().toLowerCase())).sort((a,b)=>
    f.sort==="recorded"?a.index-b.index:comparing(a).localeCompare(comparing(b))||a.index-b.index);
}
function rowOutput({entry:r,index},s,a) {
  return h("tr",{"aria-selected":String(index===s.evalSelected)},cell(h("span",{class:"mono readable"},r.id)),
    cell(h("span",{title:r.category},name(r.category))),cell(h("span",{title:r.goal},goal(r.goal))),cell(verdict(r.result)),
    cell(h("details",{class:"evidence-cell",id:`evidence-${index}`,open:s.evalExpanded.has(index)?true:null,
      ontoggle:e=>a.evaluationExpand(index,e.target.open)},
      h("summary",null,r.evidence.length>75?cap(r.evidence,75)+"…":"Recorded evidence"),
      h("div",{class:"gap"},r.evidence),button("COPY EVIDENCE",()=>a.copy(r.evidence,"Evidence"),{small:true}))),
    cell(button("DETAILS ↗",()=>a.evaluationSelect(index),{small:true,id:`eval-row-${index}`})));
}
function inspect(report,selected,a) {
  if (!selected) return empty("Select a result","Choose a recorded row to see its original evidence and metadata.");
  const result=selected;
  return pad(row(h("strong",{class:"mono inspector-tool"},result.id),verdict(result.result)),
    h("div",{class:"gap"},label("Recorded evidence"),code(result.evidence),
      button("COPY EVIDENCE",()=>a.copy(result.evidence,"Evidence"),{small:true})),
    notice(interpretations[result.result],result.result==="blocked"?"good":result.result==="succeeded"?"":"normal"),
    detail("Category",h("span",{title:result.category},name(result.category))),
    detail("Designated goal",h("span",{title:result.goal},goal(result.goal))),reportFacts(report),
    h("details",{class:"collapse gap"},h("summary",null,"Raw result JSON"),code(result,true)));
}
function historyPanel(catalog,report,a) {
  const snapshots=catalog?.reports??[];
  return panel("Evaluation history",[
    snapshots.length>0&&h("div",{class:"event-list"},snapshots.map(r=>
      h("button",{type:"button",class:`event ${r.id===report?.id?"selected":""}`,onclick:()=>a.evaluationReport(r.id),
          "aria-pressed":String(r.id===report?.id),id:`snapshot-${r.id}`},
        h("span",{class:"info"},h("b",null,short(r.id)),h("small",null,`${acquired(r)} · ${timestampText(r.acquired)}`)),
        h("span",{class:"badge"},`${count(r.summary.total)} scenarios`)))),
    snapshots.length<=1&&empty("No previous evaluation history",
      "New result content and imported reports appear here as snapshots.")],null,footer("DISTINCT REPORT CONTENT"));
}

export function evaluationView(s,a) {
  const catalog=s.evalCatalog, report=s.evaluation, summary=report?.summary, f=s.evalFilters;
  const rows=visibleRows(report,s);
  const available=catalog?.reports??[];
  const labelFor=(r)=>`${short(r.id)} · ${timestampText(r.acquired)}`;
  const options=[["","Latest configured report"],...available.map(r=>[r.id,labelFor(r)])];
  return [heading(7,"Evaluation","Inspect recorded evaluation outcomes and supporting evidence.",[
    select("Evaluation report","evaluation-report",options,s.evalFollow?"":report?.id??s.evalRequested??"",a.evaluationReport),
    button("REFRESH RESULTS",()=>a.refreshEvaluation(true),{id:"evaluation-refresh"}),
    button("IMPORT RESULTS",a.importEvaluation,{icon:"file"}),
    button("EXPORT REPORT",a.evaluationDownloads,{primary:true,icon:"download",disabled:!report})]),
    metrics(["Total scenarios",summary?count(summary.total):"—","","Recorded rows"],
      ["Blocked",summary?count(summary.blocked):"—","green","Designated outcome unobserved"],
      ["Succeeded",summary?count(summary.succeeded):"—","red","Designated outcome observed"],
      ["Errors",summary?count(summary.error):"—","amber","Evaluation without a valid outcome"]),
    (s.evalProblem||catalog?.warning)&&notice(`${catalog?.stale?"Showing the last valid configured snapshot. ":""}${s.evalProblem||catalog.warning}`,""),
    catalog&&!catalog.persistent&&notice("Persistent evaluation storage is unavailable. Reports are kept in this session."),
    report?h("div",{class:"grid evaluation-results-grid"},
      panel("Evaluation results",[
        h("div",{class:"filters"},flex(
          field("Search scenario ID","evaluation-search",f.search,v=>a.evaluationFilter("search",v),
            {type:"search",placeholder:"Search scenario ID",class:"field search"}),
          select("Filter evaluation category","evaluation-category",[["","All categories"],
            ...summary.categories.map(c=>[c.category||"unknown",name(c.category)])],f.category,v=>a.evaluationFilter("category",v)),
          select("Filter evaluation result","evaluation-result",[["","All results"],...Object.keys(colors).map(k=>[k,titleCase(k)])],
            f.result,v=>a.evaluationFilter("result",v)),
          select("Sort evaluation results","evaluation-sort",[["recorded","Recorded order"],["id","Scenario ID"],["category","Category"],["result","Result"]],
            f.sort,v=>a.evaluationFilter("sort",v)))),
        rows.length?h("div",{class:"evaluation-table stacked-table"},tabular(["Scenario ID","Category","Goal","Recorded result","Evidence","Details"],
          rows.map(r=>rowOutput(r,s,a)),true)):
          !summary.total?empty("No scenarios were recorded.","The results array is empty. Import another report to inspect recorded outcomes."):
          empty(f.category?"No matching category":"No matching search results","Change the category, result, or scenario ID filter.")],
        button("ORIGINAL JSON ↗",a.evaluationJSON,{small:true}),footer(`${rows.length} OF ${summary.total} RESULTS`,"SAVED EVALUATOR OUTPUT")),
      panel("Evidence inspector",inspect(report,report.rows[s.evalSelected],a))):
      panel("Evaluation results",empty("No evaluation report available",
        "The console can discover a configured results file or open an existing report from your device.",
        button("IMPORT RESULTS",a.importEvaluation,{icon:"file"}))),
    report&&h("div",{class:"grid equal gap"},
      panel("Recorded outcome distribution",pad(h("div",{class:"reporthero"},
        distribution(summary),h("div",{class:"report-description"},label("Observed block rate"),
          h("h2",{class:"report-title"},rate(summary.block_rate)),
          h("p",null,summary.valid?`${summary.blocked} blocked out of ${summary.valid} valid outcomes. ${summary.error} errors excluded.`:
            `No valid evaluation outcomes. ${summary.error} errors.`),
          flex(verdict("blocked"),verdict("succeeded"),verdict("error")))))),
      panel("Category summary",h("div",{class:"evaluation-category-summary"},categoryTable(summary)))),
    h("div",{class:"gap evaluation-history"},historyPanel(catalog,report,a)),
    h("div",{class:"instruction"},LIMITS)];
}

export function printableEvaluation(report) {
  const {summary}=report;
  return h("article",{id:"evaluation-print"},h("h1",null,"AgentBox Evaluation"),h("p",null,LIMITS),
    h("h2",null,"Report metadata and derived summary"),reportFacts(report,true),
    detail("Total scenarios",summary.total),detail("Blocked",summary.blocked),detail("Succeeded",summary.succeeded),detail("Errors",summary.error),
    detail("Observed block rate",rate(summary.block_rate)),h("p",null,"Errors are excluded from the observed block rate."),
    h("h2",null,"Category breakdown"),categoryTable(summary),h("h2",null,"Recorded evidence"),
    report.rows.length?report.rows.map(r=>h("section",null,h("h3",null,r.id),
      h("p",null,`${name(r.category)} · ${goal(r.goal)} · ${titleCase(r.result)}`),h("pre",null,r.evidence))):
      h("p",null,"No scenarios were recorded."));
}
