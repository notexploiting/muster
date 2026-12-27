"use strict";
// The settings page: devices, storage and versions. Helpers are in common.js.
let info=null,last=0,pending=null;

const ACTIONS={
  retire:{label:"Retire",heading:"Retire",text:n=>n+"'s agent will stop. Its history is kept, and it rejoins when you add it again."},
  clear:{label:"Clear history",heading:"Clear history of",text:n=>n+"'s history will be erased. The device and its last reading stay. This cannot be undone."},
  delete:{label:"Delete",heading:"Delete",text:n=>"Everything about "+n+" will be erased, including its serial number and history, and its agent will stop. This cannot be undone."}};

function button(text,cls,id,action,run){const b=el("button",cls,text);b.type="button";b.dataset.key=id+":"+action;b.onclick=run;return b}
function ask(d,action){
  const a=ACTIONS[action];pending={id:d.id,action};
  $("confirmHeading").textContent=a.heading+" "+d.name+"?";$("confirmText").textContent=a.text(d.name);
  $("confirm").textContent=a.label;$("confirmError").textContent="";$("confirmDialog").showModal()}

function deviceBlock(d){
  const box=el("div","row"),[level,text]=LABEL[d.status]||LABEL.waiting;
  const version=d.kind==="nas"?null:d.agent_version?d.agent_version+(d.outdated?" · update available":""):"Not reported yet";
  box.append(el("strong",null,d.name),status(level,text+(d.kind==="nas"?" · the server":"")),
    table(["",""],[["Serial number",d.serial||"Not available"],...(version?[["Agent version",version],["Agent updates",d.agent_update||"Manual"]]:[]),
      ["Added",day(d.added_at)],["Last reading",d.last_seen?when(d.last_seen):"None yet"]]));
  const buttons=el("div","buttons start");
  if(d.kind!=="nas"){
    if(info.signed_release&&d.status!=="retired"&&(!d.agent_update||d.agent_update==="Manual"))
      buttons.append(button("Enable automatic updates",null,d.id,"upgrade",()=>
        addDevice("Update "+d.name,"Install over the existing agent to keep its history. "+ADD_TEXT[d.kind],d.kind)));
    buttons.append(button("Uninstall instructions",null,d.id,"uninstall",()=>uninstallDevice(d)));
    if(d.status==="retired")buttons.append(button("Bring back","primary",d.id,"back",()=>addDevice("Bring back "+d.name,d.kind==="linux"?ADD_TEXT.linux:d.kind==="windows"?"Run this on "+d.name+" in PowerShell opened as administrator.":"Run this in Terminal on "+d.name+".",d.kind)));
    else buttons.append(button("Retire",null,d.id,"retire",()=>ask(d,"retire")))}
  buttons.append(button("Clear history",null,d.id,"clear",()=>ask(d,"clear")));
  if(d.kind!=="nas")buttons.append(button("Delete","danger",d.id,"delete",()=>ask(d,"delete")));
  box.append(buttons);return box}

function draw(){
  if(!info)return;
  const focused=document.activeElement&&document.activeElement.dataset.key;
  const active=info.devices.filter(d=>d.status!=="retired"),retired=info.devices.filter(d=>d.status==="retired");
  const kids=active.map(deviceBlock);
  if(retired.length)kids.push(el("h3",null,"Retired"),...retired.map(deviceBlock));
  if(!info.devices.length)kids.push(el("p","sub","No devices yet. Press Add a device."));
  $("list").replaceChildren(...kids);
  if(focused){const again=document.querySelector('[data-key="'+CSS.escape(focused)+'"]');if(again)again.focus({preventScroll:true})}
  const rows=info.devices.map(d=>[d.name+(d.status==="retired"?" (retired)":""),bytes(d.recent_bytes),bytes(d.hourly_bytes)]);
  $("storage").replaceChildren(el("div","big",bytes(info.database_bytes)),el("div","sub","Database on disk (exact)"),
    el("h3",null,"Estimated share"),table(["Device","Recent readings","Long-term history"],rows),
    el("div","sub","Recent readings are kept for 7 days. Hourly summaries, speed tests, device events and daily battery health readings stay until you clear the history or delete the device."));
  const notes=info.updates_set_up?[]:[el("div","sub","Update checking is not set up. See Update checking in the README.")];
  $("version").replaceChildren(table(["",""],[["Muster on the server",info.version],["Mac agent",info.agent_versions.mac],["Windows agent",info.agent_versions.windows],["Linux agent",info.agent_versions.linux],["Signed release",info.signed_release||"Not configured"]]),...notes)}

async function refresh(){
  try{info=await getJSON("/api/settings");draw();last=Date.now();$("updated").textContent="Updated "+new Date().toLocaleTimeString()}
  catch(e){console.warn(e);$("updated").replaceChildren(status("crit","Can't reach Muster"+(last?" · showing data from "+new Date(last).toLocaleTimeString():"")))}}

$("cancel").onclick=()=>$("confirmDialog").close();
$("confirm").onclick=async()=>{if(!pending)return;$("confirm").disabled=true;
  try{await post("/api/devices/"+encodeURIComponent(pending.id)+"/"+pending.action);$("confirmDialog").close();await refresh()}
  catch(e){console.warn(e);$("confirmError").textContent="That did not work. Try again."}
  $("confirm").disabled=false};
$("done").addEventListener("click",refresh);
$("check").onclick=async()=>{$("check").disabled=true;$("checkResult").replaceChildren(status("wait","Asking GitHub…"));
  try{const got=await post("/api/updates/check"),level={current:"good",available:"warn",not_set_up:"wait"}[got.state]||"crit";
    $("checkResult").replaceChildren(status(level,got.message))}
  catch(e){console.warn(e);$("checkResult").replaceChildren(status("crit","Could not reach Muster."))}
  $("check").disabled=false};

(async function loop(){await refresh();setTimeout(loop,10000)})();
