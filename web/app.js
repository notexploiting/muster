"use strict";
// The dashboard. Helpers are in common.js.
function card(id,title,...kids){$(id).replaceChildren(el("h2",null,title),...kids.filter(Boolean))}
function meter(value,label){if(!num(value))return null;const m=el("div","meter"),i=el("i");i.style.width=Math.min(100,Math.max(0,value))+"%";
  m.setAttribute("role","meter");m.setAttribute("aria-label",label);m.setAttribute("aria-valuenow",Math.round(value));m.append(i);return m}
const RANGES={hour:"Last hour",week:"Last 7 days",year:"Last year",all:"All history"};
let data=null,range="hour",history=null,historyKey="",historyAt=0,last=0;
let speeds=null,speedKey="",speedStamp=null,speedAt=0;

// Long ranges carry each step's highest value too, drawn faintly.
const METRICS={cpu:[1,100,pct],gpu:[2,100,pct],ram:[3,null,GB],temp:[4,110,deg]};
function chart(id,reading){
  if(!history)return chartMessage("Loading history…");
  const [column,limit,fmt]=METRICS[id],{points,step,from,to}=history,name=RANGES[range];
  const pts=points.filter(p=>num(p[column])),peak=points[0]&&points[0].length>5?column+4:null;
  if(!pts.length)return chartMessage(name+": no history yet",id,history);
  const series=col=>pts.filter(p=>num(p[col])).map(p=>[p[0],p[col]]);
  const lines=peak?[{cls:"peak",points:series(peak)}]:[];
  lines.push({points:series(column)});
  const low=Math.min(...pts.map(p=>p[column])),high=Math.max(...pts.map(p=>num(p[peak])?p[peak]:p[column]));
  const base=name+" · low "+fmt(low)+" · high "+fmt(high),hours=step<172800;
  const count=Math.round(step/(hours?3600:86400)),unit=hours?"hour":"day";
  const summary=base+(peak?" (faint line: highest in each "+count+" "+unit+"s)":"");
  const shortSummary=peak?base+" (faint: "+count+"-"+unit+" highs)":null;
  const time=t=>range==="hour"?clock(t):step>=86400?day(t):when(t);
  const describe=t=>{const p=pts.find(p=>p[0]===t);if(!p)return null;
    return fmt(p[column])+(num(p[peak])?" (high "+fmt(p[peak])+")":"")+" · "+time(t)};
  const max=limit||(reading&&reading.total>0?reading.total:Math.max(1,high));
  return plot({id,from,to,step,lines,max,summary,shortSummary,describe,label:name+" history"})}

function network({traffic:n,speed,tests}){
  const box=el("div","net");
  if(tests||speed)box.append(speedBlock(speed,speeds,range));  // Only Macs and the hub run speed tests.
  if(n){
    const traffic=el("div","traffic");
    traffic.append(n.error?status("warn","No traffic reading ("+n.error+")"):
      table(["Connection","Down","Up"],n.map(i=>[[i.label,i.ip].filter(Boolean).join(" · "),rate(i.down),rate(i.up)])));
    box.append(traffic)}
  return [box]}

const openSensors=new Set();
const sensorValue=new Intl.NumberFormat("en",{minimumFractionDigits:1,maximumFractionDigits:1,useGrouping:false});
function sensorDetails(sensors,device){
  if(!sensors?.length)return null;
  // The hub sends sensors in name and value order.
  const values=new Map(),groups={Chip:[],Storage:[],Battery:[],Other:[]};
  for(const [name,value] of sensors){
    if(!values.has(name))values.set(name,[]);
    values.get(name).push(sensorValue.format(value))}
  for(const [name,readings] of values){
    const group=/tdie|^(Core |Package id)/.test(name)?"Chip":name.includes("NAND")?"Storage":name.includes("gas gauge")?"Battery":"Other";
    groups[group].push([name,readings.join(" · ")+" °C"])}
  const box=el("div"),button=el("button","sensor-toggle","All sensors"),list=el("div","sensor-list");
  button.id="all-sensors";button.type="button";list.id="sensor-list";
  button.setAttribute("aria-controls",list.id);
  const showList=()=>{const open=openSensors.has(device);list.hidden=!open;button.setAttribute("aria-expanded",open)};
  showList();
  button.onclick=()=>{
    if(openSensors.has(device))openSensors.delete(device);else openSensors.add(device);
    showList()};
  list.append(...Object.entries(groups).map(([name,rows])=>kv(name,rows)).filter(Boolean));
  box.append(button,list);return box}

function temperature(t,r){
  const sensors=sensorDetails(t.sensors,r.id);
  const details=[line(num(t.chip_avg)&&"Average "+deg(t.chip_avg),num(t.ssd)&&"SSD "+deg(t.ssd)),sensors];
  if(sensors&&!num(t.chip_max)){
    const extra=el("div","details");extra.append(...details.filter(Boolean));return [extra]}
  return metric([el("div","big",deg(t.chip_max))],chart("temp",t),details)}

// One entry per card: where its reading is, its title, and how to draw it.
const CARDS=[
  ["cpu","CPU",r=>r.fast.cpu,c=>metric([el("div","big",pct(c.busy)),meter(c.busy,"CPU busy")],chart("cpu",c),[
    line(num(c.user)&&c.user+"% user",num(c.system)&&c.system+"% system"),
    c.load&&line("Load "+c.load.join(" / ")+" (1, 5, 15 min) on "+c.cores+" cores")])],
  ["gpu","GPU",r=>r.fast.gpu,g=>metric([el("div","big",pct(g.busy)),meter(g.busy,"GPU busy")],chart("gpu",g),[
    line(GB(g.mem)+" memory in use",num(g.allocated)&&GB(g.allocated)+" allocated"),
    line(num(g.renderer)&&"Renderer "+pct(g.renderer),num(g.tiler)&&"Tiler "+pct(g.tiler))])],
  ["ram","Memory",r=>r.fast.memory,m=>metric([el("div","big",GB(m.used)),meter(m.used/m.total*100,"Memory used")],chart("ram",m),[
    line("of "+GB(m.total),num(m.wired)&&GB(m.wired)+" wired",num(m.free_pct)&&m.free_pct+"% available"),
    num(m.app)&&line("App "+GB(m.app),"compressed "+GB(m.compressed)),line(num(m.cached)&&"Cached files "+GB(m.cached),num(m.unused)&&"unused "+GB(m.unused)),
    num(m.swap_total)&&line("Swap "+GB(m.swap_used)+" of "+GB(m.swap_total))])],
  ["temp","Temperature (hottest sensor)",r=>r.fast.temps,temperature],
  ["net","Network",r=>r.fast.network||r.speed?{traffic:r.fast.network,speed:r.speed,tests:r.kind==="mac"||r.kind==="nas"}:null,network],
  ["disk","Disk",r=>r.slow.disk,d=>[el("div","big",dec(d.free)+" free"),meter((1-d.free/d.total)*100,"Disk used"),line("of "+dec(d.total))]],
  ["power","Power",r=>r.fast.battery,(b,r)=>{const h=r.hardware&&r.hardware.battery,has=num(b.percent);return[el("div","big",has?b.percent+"%":b.source||"Unknown"),
    has?meter(b.percent,"Battery charge"):null,has?line(b.source,b.state,b.remaining):line("No battery"),
    h?line("Health: "+(h.condition||"?"),h.capacity&&"capacity "+h.capacity,h.cycles!=null&&h.cycles+" cycles"):null]}],
  ["model","Local model (Bionic)",r=>r.slow.model,(md,r)=>{const kids=md.models.map(x=>{const w=el("div");w.append(el("div","big",String(x.status||"?")),el("div",null,String(x.identifier)),
      el("div","sub","Context limit "+Number(x.contextLength).toLocaleString()+" of "+Number(x.maxContextLength).toLocaleString()+" · "+GB(x.sizeBytes)+" · "+x.queued+" queued"));return w});
    if(!kids.length)kids.push(status("warn",md.running?"No model loaded":"Bionic is not running"));
    const e=r.slow.errors;if(e&&!e.error)kids.push(status(e.age!=null&&e.age<1800?"crit":e.today?"warn":"good",e.today+" GPU out-of-memory times logged today"+(e.last?" · last "+e.last:"")));return kids}],
  ["pcpu","Busiest processes",r=>r.slow.processes,p=>[table(["Process","CPU (one core = 100%)"],p.cpu.map(q=>[q.name,num(q.cpu)?q.cpu.toFixed(1)+"%":"–"]))]],
  ["pmem","Largest processes",r=>r.slow.processes,p=>[table(["Process","Memory"],p.mem.map(q=>[q.name,GB(q.rss)]))]],
  ["specs","About this device",r=>r.hardware,specs]];

function kv(title,rows){const shown=rows.filter(([,v])=>v!=null&&v!=="");if(!shown.length)return null;
  const w=el("div"),t=el("table");for(const [k,v] of shown){const tr=el("tr");tr.append(el("td",null,k),el("td","n",String(v)));t.append(tr)}w.append(el("h3",null,title),t);return w}
function specs(x,r){
  const up=r.fast.uptime,box=el("div","specs"),pc=x.platform==="windows";
  box.append(...[
    kv("Machine",[["Model",x.product],["Serial number",r.serial],["Year",x.year],["Model identifier",x.identifier],["Model number",x.model_number],["macOS",x.macos&&x.macos+" ("+x.build+")"],["System",x.os],["Build",pc?x.build:null],["Kernel",x.kernel],["Firmware",x.firmware],["Uptime",up&&num(up.boot)?span(r.seen-up.boot):null]]),
    kv("Chip",[[pc||x.platform==="linux"?"Processor":"System on chip",x.chip],["Architecture",x.arch],["CPU cores",x.cores&&x.cores+" ("+x.threads+" threads)"],...(x.clusters||[]).map(c=>[c.name+" cores",c.cores+" · L2 "+size(c.l2)+" per "+c.per_l2+" · L1 "+size(c.l1i)+" + "+size(c.l1d)]),["GPU cores",x.gpu_cores],...(x.graphics||[]).map(g=>["Graphics",g]),["Graphics API",x.metal],["Neural Engine*",x.neural_cores&&x.neural_cores+" cores"]]),
    kv("Memory",[[x.unified?"Unified memory":"Memory",num(x.memory)?+(x.memory/2**30).toFixed(1)+" GB":null],["Type",x.memory_type],["Maker",x.memory_maker],["Bandwidth*",x.bandwidth&&x.bandwidth+" GB/s"]]),
    kv("Storage and displays",[...(x.drives||[]).flatMap(v=>[["Drive",v.name],["Capacity",dec(v.size)],[pc?"Health":"SMART status",v.smart],["TRIM",v.trim]]),...(x.displays||[]).map(s=>[s.main?"Main display":"Display",[s.name==="spdisplays_display"?null:s.name,s.resolution].filter(Boolean).join(" · ")])])
  ].filter(Boolean));
  return[box,x.neural_cores||x.bandwidth?el("div","sub","* Apple's published figure for this chip, not measured on this device."):null]}

// The device's readings and identity in one shape.
const readings=d=>({id:d.id,kind:d.kind,fast:d.sections.fast||{},slow:d.sections.slow||{},hardware:(d.sections.hardware||{}).hardware,speed:d.sections.speed,seen:d.last_seen,serial:d.serial});

function alertsFor(d){
  if(d.status==="waiting")return[["warn","Waiting for the first reading"]];
  if(d.status!=="online")return[["crit","Offline · showing the last reading, from "+when(d.last_seen)]];
  const r=readings(d),m=r.fast.memory,t=r.fast.temps,md=r.slow.model,e=r.slow.errors,dk=r.slow.disk,out=[];
  if(m&&num(m.free_pct)){if(m.free_pct<10)out.push(["crit","Memory is nearly full ("+m.free_pct+"% available)"]);else if(m.free_pct<20)out.push(["warn","Memory is getting low ("+m.free_pct+"% available)"])}
  if(t&&!t.error){if(t.warning)out.push(["crit","macOS reports a thermal warning"]);else if(num(t.chip_max)&&t.chip_max>=95)out.push(["warn","Chip is hot ("+deg(t.chip_max)+")"])}
  if(md&&!md.error&&!md.running)out.push(["warn","Bionic is not running"]);
  if(e&&e.age!=null&&e.age<1800)out.push(["crit","GPU ran out of memory "+Math.round(e.age/60)+" min ago"]);
  if(dk&&dk.free/dk.total<.1)out.push(["warn","Less than 10% of disk is free"]);
  if(r.fast.agent_update==="Rolled back")out.push(["warn","Agent update rolled back. Waiting for a newer signed release."]);
  else if(r.fast.agent_update==="Check failed")out.push(["warn","Agent update check failed. The agent will retry automatically."]);
  else if(d.outdated&&r.fast.agent_update)out.push(["warn","Agent version differs from the server. Automatic updates are enabled."]);
  else if(d.outdated)out.push(["warn","Agent update available: press Add a device and run the command on this "+(d.kind==="windows"?"PC":d.kind==="linux"?"Linux device":"Mac")]);
  return out}

function deviceButton(d,chosen){
  const b=el("button","device"),[level,text]=LABEL[d.status]||LABEL.waiting;
  b.type="button";b.dataset.id=d.id;b.setAttribute("aria-pressed",d.id===chosen);b.onclick=()=>{location.hash=d.id};
  b.append(el("strong",null,d.name),status(level,text+(d.outdated?" · update available":"")));
  try{const r=readings(d),x=r.hardware,f=r.fast;
    if(x&&!x.error)b.append(line(x.product,x.chip,num(x.memory)&&Math.round(x.memory/2**30)+" GB")||"");
    if(d.status==="online")b.append(line(f.cpu&&"CPU "+pct(f.cpu.busy),f.gpu&&"GPU "+pct(f.gpu.busy),f.memory&&"RAM "+pct(f.memory.used/f.memory.total*100),
      f.temps&&num(f.temps.chip_max)&&deg(f.temps.chip_max),f.battery&&num(f.battery.percent)&&"battery "+f.battery.percent+"%")||"");
    else if(d.last_seen)b.append(el("div","sub","Last reading "+when(d.last_seen)))}catch(e){console.warn(e)}
  return b}

const narrow=matchMedia("(max-width: 699px)");
function chosenDevice(){
  if(!data)return null;
  const picked=data.devices.find(d=>d.id===location.hash.slice(1));
  return picked||(narrow.matches?null:data.devices[0]||null)}

let drawnDevice=null,drawnRange=range;
function draw(){
  if(!data)return;
  const d=chosenDevice(),focused=document.activeElement&&document.activeElement.dataset.id;
  const device=d&&d.id;
  const sensorsFocused=device===drawnDevice&&document.activeElement?.id==="all-sensors";
  if(device!==drawnDevice||range!==drawnRange){clearPin();drawnDevice=device;drawnRange=range}
  document.body.classList.toggle("picked",!!d&&location.hash.slice(1)===d.id);
  $("empty").hidden=data.devices.length>0;
  $("devices").replaceChildren(...data.devices.map(x=>deviceButton(x,d&&d.id)));
  if(focused){const again=[...$("devices").children].find(b=>b.dataset.id===focused);if(again)again.focus({preventScroll:true})}
  $("detail").hidden=!d;
  if(!d)return;
  $("title").textContent=d.name;
  const alerts=alertsFor(d);
  card("alerts","Alerts",...(alerts.length?alerts.map(a=>status(...a)):[status("good","Nothing needs attention")]));
  const r=readings(d);
  drawTimeline(d.id);
  if(historyKey!==d.id+range)history=null;
  if(speedKey!==d.id+range)speeds=null;
  for(const [id,title,pick,render] of CARDS){
    const value=pick(r);
    $(id).hidden=value==null;
    if(value==null)continue;
    try{
      if(value.error){
        const failed=status("warn","No reading ("+value.error+")");
        card(id,title,...(METRICS[id]?metric([failed],chart(id),[]):[failed]))}
      else card(id,title,...render(value,r))}
    catch(e){
      console.warn(id,e);
      const failed=status("warn","No reading");
      card(id,title,...(METRICS[id]?metric([failed],chartMessage(),[]):[failed]))}}
  if(sensorsFocused)$("all-sensors")?.focus({preventScroll:true});
  fitSummaries()}


async function loadHistory(){
  const d=chosenDevice();if(!d)return;
  const key=d.id+range,wait=range==="hour"?4000:range==="week"?60000:300000;
  if(historyKey===key&&history&&Date.now()-historyAt<wait)return;
  const got=await getJSON("/api/devices/"+d.id+"/history?range="+range);
  const now=chosenDevice();
  if(now&&now.id+range===key){history=got;historyKey=key;historyAt=Date.now()}}

// Speed results change a few times a day: fetched for a new result, device or range, else each minute.
async function loadSpeeds(){
  const d=chosenDevice();if(!d||!d.sections.speed)return;
  const key=d.id+range,stamp=d.sections.speed.at;
  if(speedKey===key&&speedStamp===stamp&&speeds&&Date.now()-speedAt<60000)return;
  const got=await getJSON("/api/devices/"+d.id+"/speed?range="+range);
  const now=chosenDevice();
  if(now&&now.id+range===key){speeds=got;speedKey=key;speedStamp=stamp;speedAt=Date.now()}}

const loadCharts=()=>Promise.all([loadHistory(),loadSpeeds(),loadTimeline()].map(p=>p.catch(e=>console.warn(e))));

async function refresh(){
  try{data=await getJSON("/api/devices");await loadCharts();draw();last=Date.now();
    $("updated").textContent="Updated "+new Date().toLocaleTimeString()+" · refreshes every 5 s"}
  catch(e){console.warn(e);$("updated").replaceChildren(status("crit","Can't reach Muster"+(last?" · showing data from "+new Date(last).toLocaleTimeString():"")))}}

async function show(){draw();await loadCharts();draw()}
addEventListener("hashchange",()=>{scrollTo(0,0);show()});
narrow.addEventListener("change",draw);
$("back").onclick=()=>{location.hash=""};
for(const b of $("range").children)b.onclick=()=>{range=b.dataset.range;for(const o of $("range").children)o.setAttribute("aria-pressed",o===b);show()};

(async function loop(){await refresh();setTimeout(loop,5000)})();
