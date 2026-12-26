"use strict";
// Chart nodes are replaced during refresh; the selected time lives here.
const plots=new WeakMap();
let pin=null,pinnedReadout=null;

function chartMessage(message,id,bounds){
  const graph=el("div","graph"),readout=el("div","readout sub");
  if(message)graph.append(el("div","sub",message));
  if(bounds&&pin&&pin.id===id){
    readout.dataset.summary="";
    showPin({from:bounds.from,to:bounds.to,describe:()=>null,readout})}
  return {graph,readout}}

function metric(reading,{graph,readout},details){
  const figure=el("div","reading"),extra=el("div","details");
  figure.append(...reading.filter(Boolean));extra.append(...details.filter(Boolean));
  return [figure,graph,readout,extra]}

function fitSummary(readout){
  const {summary,shortSummary}=readout.dataset;
  if(readout.textContent!==summary)readout.textContent=summary;
  if(shortSummary&&readout.scrollHeight>readout.clientHeight)readout.textContent=shortSummary}

function fitSummaries(){
  for(const readout of document.querySelectorAll(".readout[data-short-summary]")){
    if(readout!==pinnedReadout&&!readout.closest("[hidden]"))fitSummary(readout)}}

function clearPin(){
  if(pinnedReadout)fitSummary(pinnedReadout);
  pin=null;pinnedReadout=null}

function showPin({from,to,describe,readout}){
  const text=pin.t<from||pin.t>to?null:pin.gap?"No reading then":describe(pin.t);
  if(!text){clearPin();return}
  pinnedReadout=readout;readout.textContent=text}

function plot({id,from,to,step,lines,min=0,max,summary,shortSummary,describe,label}){
  const {graph,readout}=chartMessage();
  readout.dataset.summary=summary;readout.textContent=summary;
  if(shortSummary)readout.dataset.shortSummary=shortSummary;
  const ns="http://www.w3.org/2000/svg",s=document.createElementNS(ns,"svg");
  s.setAttribute("viewBox","0 0 100 48");s.setAttribute("preserveAspectRatio","none");
  s.setAttribute("role","img");s.setAttribute("aria-label",label);
  const x=t=>Math.max(0,Math.min(100,(t-from)/Math.max(1,to-from)*100)),y=v=>46-(Math.max(min,Math.min(v,max))-min)/(max-min)*44;
  for(const {cls,points} of lines){
    let run=[],last;
    const flush=()=>{if(!run.length)return;const p=document.createElementNS(ns,"polyline");
      if(run.length===1)run.push([x(last)+.2,run[0][1]]);
      p.setAttribute("points",run.join(" "));if(cls)p.setAttribute("class",cls);s.append(p);run=[]};
    for(const [t,v] of points){
      if(run.length&&t-last>step*2.5)flush();
      run.push([x(t),y(v)]);last=t}
    flush()}
  const points=lines.find(line=>line.cls!=="peak").points;
  const chart={id,from,to,step,points,describe,graph,readout};
  plots.set(graph,chart);graph.append(s);
  if(pin&&pin.id===id)showPin(chart);
  return {graph,readout}}

const eventPlot=e=>plots.get(e.target.closest?.(".graph"));
function pickTime(e,chart,kind){
  const {id,from,to,step,points,graph}=chart,r=graph.getBoundingClientRect();
  if(!r.width)return;
  const t=from+Math.max(0,Math.min(1,(e.clientX-r.left)/r.width))*(to-from);
  let near=null;
  for(const [time] of points){
    if(time<from||time>to)continue;
    if(near===null||Math.abs(time-t)<Math.abs(near-t))near=time}
  const gap=near===null||Math.abs(near-t)>Math.max(step*1.25,(to-from)*3/r.width);
  if(pinnedReadout&&pinnedReadout!==chart.readout)clearPin();
  pin={id,t:gap?t:near,kind,gap};showPin(chart)}

function leaveGraph(){if(pin&&pin.kind==="mouse")clearPin()}
document.addEventListener("pointermove",e=>{
  if(e.pointerType&&e.pointerType!=="mouse")return;
  const chart=eventPlot(e);
  if(chart)pickTime(e,chart,"mouse");else leaveGraph()});
document.addEventListener("pointerout",e=>{if(!e.relatedTarget&&(!e.pointerType||e.pointerType==="mouse"))leaveGraph()});
addEventListener("blur",leaveGraph);

let tap=false;
document.addEventListener("pointerdown",e=>{tap=e.pointerType==="touch"});
document.addEventListener("pointercancel",()=>{tap=false});
document.addEventListener("click",e=>{
  const chart=eventPlot(e),touch=e.pointerType?e.pointerType==="touch":tap||e.sourceCapabilities?.firesTouchEvents;
  tap=false;
  if(!chart)clearPin();
  else if(touch)pickTime(e,chart,"touch")});
addEventListener("resize",fitSummaries);
