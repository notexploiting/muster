"use strict";
// The internet speed part of the Network card. Helpers are in common.js.
const mbps=v=>!num(v)?"–":v<10?v.toFixed(1):String(Math.round(v));
const SPEED_RANGES={hour:"7 days",week:"7 days",year:"Year",all:"All history"};

// Download (solid) and upload (dashed) on one scale from zero. Points are [t, down, up, ping, server].
function speedChart(history,range){
  if(!history)return chartMessage("Loading history…");
  const {points,step,from,to}=history,name=SPEED_RANGES[range],daily=step>=86400;
  if(!points.length)return chartMessage(name+": no history yet","speed",history);
  const max=Math.max(1,...points.map(p=>Math.max(p[1],p[2])));
  // The server can be set to test less often, so a gap is judged by the usual spacing of the results.
  const gaps=points.slice(1).map((p,i)=>p[0]-points[i][0]).sort((a,b)=>a-b);
  const usual=Math.max(step,gaps.length>2?gaps[Math.floor((gaps.length-1)/2)]:0);
  const series=col=>points.map(p=>[p[0],p[col]]);
  const lines=[{cls:"down",points:series(1)},{cls:"up",points:series(2)}];
  const spread=col=>{const v=points.map(p=>p[col]),fmt=n=>mbps(n).replace(/\.0$/,"");
    const low=fmt(Math.min(...v)),high=fmt(Math.max(...v));return low===high?low:low+"–"+high};
  const summary=name+(daily?", daily averages":"")+" · ↓ "+spread(1)+" · ↑ "+spread(2)+" Mbps · ↑ dashed";
  const describe=t=>{const p=points.find(p=>p[0]===t);if(!p)return null;
    return "↓ "+mbps(p[1])+" ↑ "+mbps(p[2])+" Mbps · "+(daily?day(t):when(t))};
  return plot({id:"speed",from,to,step:usual,lines,max,summary,describe,label:name+" of internet speed tests"})}

// section is the device's latest {result, failed}, or undefined before its first test.
function speedBlock(section,history,range){
  const box=el("div","speed"),got=section&&section.result,failed=section&&section.failed;
  const ago=t=>{const s=Date.now()/1000-t;return s<60?"just now":span(s)+" ago"};
  const reading=[],details=[];
  box.append(el("h3",null,"Internet speed"+(got?" · tested "+ago(got.t):"")));
  if(got){
    const figures=el("div","figures");
    for(const [arrow,label,v] of [["↓","Download",got.down],["↑","Upload",got.up]]){
      const f=el("div","big",arrow+" "+mbps(v)+" ");f.title=label;f.setAttribute("aria-label",label+" "+mbps(v)+" Mbps");f.append(el("small",null,"Mbps"));figures.append(f)}
    reading.push(figures);
    details.push(line(num(got.ping)&&"latency "+Math.round(got.ping)+" ms",got.server&&"via "+got.server))}
  else reading.push(el("div","sub","No speed test yet"));
  if(num(failed)&&(!got||failed>got.t))details.push(status("warn","Last test failed · "+when(failed)));
  box.append(...metric(reading,got?speedChart(history,range):chartMessage(),details));
  return box}
