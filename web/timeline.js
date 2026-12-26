"use strict";
// Device events and daily battery health cover the device's lifetime, independent of the live chart range.
let timeline=null,shownTimeline=null;
const batteryDate=new Intl.DateTimeFormat([],{year:"numeric",month:"short",day:"numeric",timeZone:"UTC"});
const batteryDay=t=>batteryDate.format(new Date(t*1000));

async function loadTimeline(){
  const d=chosenDevice();if(!d)return;
  // The server refreshes its hardware timestamp every five seconds.
  const stamp=d.kind==="nas"?null:d.sections.hardware?.at;
  if(timeline?.id===d.id&&timeline.stamp===stamp&&Date.now()-timeline.fetched<60000)return;
  let result;
  try{result=await getJSON("/api/devices/"+d.id+"/timeline")}
  catch(e){console.warn(e);result=null}
  if(chosenDevice()?.id!==d.id)return;
  if(timeline?.id===d.id&&JSON.stringify(timeline.result)===JSON.stringify(result)){
    timeline.stamp=stamp;timeline.fetched=Date.now()}
  else timeline={id:d.id,stamp,fetched:Date.now(),result}}

function eventList(events){
  if(!events.length)return line("No device events yet.");
  const list=el("ol","events");
  list.setAttribute("aria-label","Most recent device events");
  for(const {at,text} of events){
    const row=el("li"),time=el("time","sub",day(at)+" · "+clock(at));
    time.dateTime=new Date(at*1000).toISOString();
    row.append(time,el("div",null,text));list.append(row)}
  return list}

function healthTrend(rows){
  const first=rows[0],last=rows[rows.length-1];
  const delta=+(last.capacity-first.capacity).toFixed(2);
  const change=!delta?"Unchanged":(delta>0?"Up ":"Down ")+Math.abs(delta)+" percentage "+(Math.abs(delta)===1?"point":"points");
  const summary=change+" since "+batteryDay(first.at)+" ("+first.capacity+"%)";
  const points=rows.map(r=>[r.at,r.capacity]),values=rows.map(r=>r.capacity);
  const min=Math.max(0,Math.floor(Math.min(...values))-2),max=Math.min(100,Math.ceil(Math.max(...values))+2);
  const describe=t=>{const r=rows.find(r=>r.at===t);if(!r)return null;
    return [batteryDay(t),r.capacity+"%",num(r.cycles)&&r.cycles+" cycles"].filter(Boolean).join(" · ")};
  const {graph,readout}=plot({id:"health",from:first.at,to:last.at,step:86400,lines:[{points}],min,max,summary,describe,
    label:"Daily maximum capacity from "+batteryDay(first.at)+" to "+batteryDay(last.at)+". "+summary});
  const scale=el("div","scale");
  scale.append(el("span",null,max+"%"),el("span",null,min+"%"));
  const chart=el("div","trend");chart.append(scale,graph);
  return [chart,readout]}

function batteryHealth(rows){
  const capacity=rows.filter(r=>num(r.capacity)),cycles=rows.filter(r=>num(r.cycles));
  const figures=el("div","figures"),kids=[figures];
  for(const [series,key,title] of [[capacity,"capacity","Maximum capacity"],[cycles,"cycles","Cycles"]]){
    if(!series.length)continue;
    const last=series[series.length-1],box=el("div");
    box.append(el("h3",null,title),el("div","big",last[key]+(key==="capacity"?"%":"")),line(batteryDay(last.at)+" UTC"));
    figures.append(box)}
  if(capacity.length>1)kids.push(...healthTrend(capacity));
  else kids.push(line(capacity.length?"The capacity trend starts after a second day of readings.":"Maximum capacity unavailable."));
  if(rows.length>1){
    const details=el("details"),summary=el("summary",null,"Daily readings ("+rows.length+")");
    details.append(summary);
    details.ontoggle=()=>{
      if(!details.open||details.children.length>1)return;
      const box=el("div","daily");box.tabIndex=0;
      box.append(table(["Date (UTC)","Capacity","Cycles"],rows.slice().reverse().map(r=>[
        batteryDay(r.at),num(r.capacity)?r.capacity+"%":"–",r.cycles??"–"])));
      details.append(box)};
    kids.push(details)}
  return kids}

function drawTimeline(id){
  const current=timeline?.id===id?timeline:null;
  // Keep the list's scroll position, keyboard focus and expanded readings during regular refreshes.
  if(current&&shownTimeline===current)return;
  shownTimeline=current;
  const result=current?.result,hasBattery=!!result?.battery.length;
  $("timeline").classList.toggle("wide",!hasBattery);
  $("health").hidden=!hasBattery;
  card("timeline","Device history",result?eventList(result.events):line(current?"Couldn’t load device history. Retrying in a minute.":"Loading history…"));
  if(result&&result.events.length===100)$("timeline").append(line("Showing the latest 100 events."));
  const list=$("timeline").querySelector(".events");
  if(list&&list.scrollHeight>list.clientHeight)list.tabIndex=0;
  if(hasBattery)card("health","Battery health",...batteryHealth(result.battery))}
