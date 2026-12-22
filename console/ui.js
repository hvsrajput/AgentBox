const iconPaths = {
trace:'<path d="M4 5h16M4 12h16M4 19h16"/><circle cx="8" cy="5" r="2" fill="#0a0a0a"/><circle cx="15" cy="12" r="2" fill="#0a0a0a"/><circle cx="10" cy="19" r="2" fill="#0a0a0a"/>',
replay:'<path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5"/><path d="m10 8 6 4-6 4Z"/>',
policy:'<path d="m12 3 8 3v6q0 6-8 9-8-3-8-9V6Z"/><path d="m8 12 3 3 5-6"/>',
live:'<path d="M2 12h5l3-8 4 16 3-8h5"/>',
audit:'<path d="M5 3h10l4 4v14H5Z M14 3v5h5M8 12h8M8 16h6"/>',
play:'<path d="m6 4 13 8-13 8Z" fill="currentColor"/>',
file:'<path d="M5 3h10l4 4v14H5Z M14 3v5h5 M8 13h8 M8 17h5"/>',
shell:'<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m6 9 3 3-3 3m6 0h5"/>',
message:'<path d="M3 4h18v13H9l-6 4Z M7 9h10M7 13h6"/>',
download:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
copy:'<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 5V3H3v13h2"/>'
};

export const $ = (id) => document.getElementById(id);
export const cap = (value, size = 180) => String(value ?? "").slice(0, size);
export const known = (value) => value ?? "Not recorded";
export const titleCase = (value) => ({llm:"Model output", needs_approval:"Approval required",
  not_reached:"Not reached", invalid_request:"Invalid request", budget_exceeded:"Budget exceeded",
  unknown:"Unknown"}[value] ?? String(value || "Unknown").replaceAll("_"," ").replace(/^./, x=>x.toUpperCase()));
export function time(milliseconds) {
  if (!Number.isFinite(milliseconds) || milliseconds<0) return "Not recorded";
  if (milliseconds<1 && milliseconds>0) return "<1 ms";
  if (milliseconds<1000) return `${Math.min(999,Math.round(milliseconds))} ms`;
  if (milliseconds<60000) return `${(Math.floor(milliseconds/10)/100).toFixed(2)} s`;
  const seconds=Math.floor(milliseconds/1000);
  const mins=Math.floor(seconds/60)%60;
  const remainder=seconds%60;
  if (seconds<3600) return `${mins}m ${remainder}s`;
  return `${Math.floor(seconds/3600)}h ${String(mins).padStart(2,"0")}m ${String(remainder).padStart(2,"0")}s`;
}
export function duration(milliseconds) {
  return h("span",{class:"duration",title:Number.isFinite(milliseconds)?`Recorded: ${milliseconds} ms`:null},time(milliseconds));
}

const zones = new Set(["local","UTC","Asia/Kolkata"]);
function savedZone() {
  try { return localStorage.getItem("agentbox-timezone"); } catch { return null; }
}
let displayZone=zones.has(savedZone())?savedZone():"local";
const formatters=new Map();
export const timezonePreference=()=>displayZone;
export const timezone=()=>displayZone==="local"?Intl.DateTimeFormat().resolvedOptions().timeZone??"UTC":displayZone;
export function setTimezone(zone) {
  if (!zones.has(zone)) return;
  displayZone=zone;
  try { localStorage.setItem("agentbox-timezone",zone); } catch { /* Private window preference is in memory. */ }
}
function parts(date,options) {
  const key=`${timezone()}${JSON.stringify(options)}`;
  if (!formatters.has(key)) formatters.set(key,new Intl.DateTimeFormat("en-GB",{timeZone:timezone(),...options}));
  return formatters.get(key).formatToParts(date);
}
export function dateDisplay(value) {
  const date=typeof value==="number"?new Date(value*1000):typeof value==="string"?new Date(value):null;
  if (!date||!Number.isFinite(date.getTime())) return null;
  const day=parts(date,{day:"2-digit",month:"short",year:"numeric"}).map(p=>p.value).join("");
  const clock=parts(date,{hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23",timeZoneName:"short"});
  const short=clock.filter(p=>p.type!=="timeZoneName").map(p=>p.value).join("").trim();
  const zone=timezone()==="Asia/Kolkata"?"IST":clock.find(p=>p.type==="timeZoneName").value;
  return {day,clock:`${short} ${zone}`,canonical:typeof value==="string"&&value.endsWith("Z")?value:date.toISOString()};
}
export function timestampText(value) {
  const d=dateDisplay(value);
  return d?`${d.day}, ${d.clock}`:"Not recorded";
}
export function wall(value, format="full") {
  const d=dateDisplay(value);
  if (!d) return h("span",{class:"muted"},"Not recorded");
  const pieces=format==="compact"?[h("span",null,d.day),h("span",null,d.clock)]:
    format==="clock"?d.clock:`${d.day}, ${d.clock}`;
  return h("time",{class:`timestamp timestamp-${format}`,datetime:d.canonical,title:`${d.canonical} UTC`},pieces);
}
export const shortRunId = id=>id.length>15?`${id.slice(0,8)}…${id.slice(-4)}`:id;
export const count = (n) => Number.isFinite(n) ? String(n).padStart(2,"0") : "—";
export const query = (values) => new URLSearchParams(values).toString();

export function h(tag, attributes, ...children) {
  const node = document.createElement(tag);
  for (const [key,value] of Object.entries(attributes ?? {})) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2),value);
    else if (["checked","selected","disabled","value"].includes(key)) node[key] = value;
    else if (value!==null && value!==false && value!==undefined) node.setAttribute(key,value);
  }
  for (const child of children.flat(Infinity)) {
    if (child!==null && child!==false && child!==undefined) node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
export function icon(key) {
  const node = document.createElementNS("http://www.w3.org/2000/svg","svg");
  for (const [k,v] of Object.entries({width:15,height:15,viewBox:"0 0 24 24",fill:"none",stroke:"currentColor",
    "stroke-width":1.6,"stroke-linecap":"round","stroke-linejoin":"round","aria-hidden":"true"})) node.setAttribute(k,v);
  // The only HTML fragments are the fixed SVG path literals from the local design.
  node.innerHTML = Object.hasOwn(iconPaths,key) ? iconPaths[key] : "";
  return node;
}
export function button(label, action, options={}) {
  const {primary,small,disabled,icon: glyph,id,ariaLabel,className=""}=options;
  return h("button",{type:"button",id,"aria-label":ariaLabel,disabled:!!disabled,onclick:action,
    class:[primary&&"primary", small&&"smallbtn", glyph&&"icon-button",className].filter(Boolean).join(" ")},
    glyph&&icon(glyph),label);
}
export function badge(status) {
  const tone = ["allowed","completed","success","observed","pass"].includes(status) ? "ok" :
    ["blocked","failed","invalid_request","error"].includes(status) ? "bad" :
    ["warning","review","needs_approval","incomplete","budget_exceeded"].includes(status) ? "warn" : status==="running" ? "blue" : "";
  return h("span",{class:`badge ${tone}`},titleCase(status));
}
export function panel(name, body, action=null, bottom=null) {
  return h("section",{class:"panel"},h("div",{class:"panelhead"},h("h2",null,name),action),
    body,bottom&&h("div",{class:"panelbottom"},bottom));
}
export const pad = (...children) => h("div",{class:"pad"},children);
export const row = (...children) => h("div",{class:"row"},children);
export const flex = (...children) => h("div",{class:"flex"},children);
export const field = (label,id,value,change,attributes={}) =>
  h("input",{class:"field","aria-label":label,id,value,...attributes,[attributes.type==="search"?"oninput":"onchange"]:e=>change(e.target.value)});
export const label = (s) => h("div",{class:"label"},s);
export const notice = (s,tone="normal") => h("div",{class:`notice ${tone}`},s);
export const detail = (key,value) => h("div",{class:"detail"},h("span",null,key),h("span",null,known(value)));
export const empty = (title,body,action) => h("div",{class:"empty"},h("h2",null,title),h("p",null,body),action);
export const ratio = (a,b) => h("span",{class:"metric-ratio"},known(a)," ",h("span",null,`/ ${known(b)}`));
export function metrics(...items) {
  return h("div",{class:"metrics"},items.map(([title,value,tone,caption])=>
    h("div",{class:"metric"},h("div",{class:"eyebrow"},title),h("span",{class:`value ${tone??""}`},value),h("small",null,caption))));
}
export function select(labelName,id,options,value,change) {
  const el = h("select",{"aria-label":labelName,id,onchange:e=>change(e.target.value)},
    options.map(([val,name])=>h("option",{value:val},name)));
  el.value=String(value);
  return el;
}
export function code(value,highlight=false) {
  const source=typeof value==="string"&&!highlight ? value : JSON.stringify(value,null,2) ?? "Not recorded";
  const clipped=source.length>12000 ? source.slice(0,12000)+"\n… Preview truncated. Open raw JSON for the complete evidence." : source;
  const el=h("pre",{class:"code",tabindex:"0"});
  if (!highlight) { el.textContent=clipped; return el; }
  let offset=0;
  for (const match of clipped.matchAll(/"(?:[^"\\]|\\.)*"(\s*:)?/g)) {
    el.append(document.createTextNode(clipped.slice(offset,match.index)),h("span",{class:match[1]?"key":"str"},match[0]));
    offset=match.index+match[0].length;
  }
  el.append(document.createTextNode(clipped.slice(offset)));
  return el;
}
export function output(title,value) {
  if (typeof value!=="string" || value.length<600) return [label(title),code(value??"Not recorded")];
  const box=h("details",{class:"collapse"},h("summary",null,`${title} · ${value.length.toLocaleString()} characters`));
  box.addEventListener("toggle",()=>{if(box.open&&box.children.length===1) box.append(code(value));});
  return box;
}
export function heading(index,name,description,actions) {
  const canvas=h("canvas",{width:710,height:260});
  const ctx=canvas.getContext("2d");
  for(let y=0;y<260;y+=8) for(let x=0;x<710;x+=8) {
    const curve=Math.sin(x/105+y/59)*.27+Math.cos(y/33-x/90)*.23+.5;
    if (((x*5+y*13+x*y*7)%173)/173<curve*.92) {
      ctx.fillStyle=`rgba(255,65,12,${.15+curve*.65})`;
      ctx.fillRect(x,y,3.2,3.2);
    }
  }
  return h("div",{class:"title row"},h("div",{class:"titlecontent"},
    h("div",{class:"eyebrow"},`[ ${String(index).padStart(2,"0")} / 07 · AGENTBOX ]`),h("h1",null,name),h("p",null,description)),
    h("div",{class:"actions"},actions),h("div",{class:"pattern","aria-hidden":"true"},canvas));
}
export function switchOption(title,description,on,change) {
  return h("label",{class:"option"},h("div",null,h("h3",null,title),h("small",{class:"mono"},description)),
    h("span",{class:"switch"},h("input",{type:"checkbox",checked:on,"aria-label":title,onchange:e=>change(e.target.checked)}),h("i")));
}
export function tabular(headers,body,stacked=false) {
  if (stacked) {
    for(const row of body) {
      row.setAttribute("role","row");
      Array.from(row.cells).forEach((cell,i)=>{
        cell.setAttribute("role","cell");
        cell.dataset.label=headers[i];
      });
    }
  }
  return h("div",{class:"table-scroll",tabindex:"0"},h("table",{role:stacked?"table":null},
    h("thead",{role:stacked?"rowgroup":null},h("tr",{role:stacked?"row":null},
      headers.map(t=>h("th",{scope:"col",role:stacked?"columnheader":null},t)))),
    h("tbody",{role:stacked?"rowgroup":null},body)));
}
export const cell = (child) => h("td",null,child);
export const footer = (...children) => children.map(value=>h("span",null,value));
