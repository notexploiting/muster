"use strict";
// Shared by the dashboard and the settings page. Everything a device reports is shown with
// textContent, never as HTML.
const $=id=>document.getElementById(id);
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
const num=v=>typeof v==="number"&&isFinite(v);
const GB=b=>num(b)?(b/2**30).toFixed(1)+" GB":"–";
const pct=v=>num(v)?Math.round(v)+"%":"–";
const deg=v=>num(v)?v.toFixed(0)+" °C":"–";
const rate=b=>!num(b)?"–":b>=1e6?(b/1e6).toFixed(1)+" MB/s":(b/1e3).toFixed(0)+" kB/s";
const dec=b=>!num(b)?null:b>=1e12?(b/1e12).toFixed(2)+" TB":(b/1e9).toFixed(1)+" GB";
const size=b=>b>=2**20?(b/2**20).toFixed(0)+" MB":(b/1024).toFixed(0)+" KB";
const bytes=b=>!num(b)?"–":b>=2**30?(b/2**30).toFixed(2)+" GB":b>=2**20?(b/2**20).toFixed(1)+" MB":Math.max(1,Math.round(b/1024))+" KB";
const span=s=>{const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);return d?d+" d "+h+" h":h?h+" h "+m+" min":m+" min"};
const when=t=>new Date(t*1000).toLocaleString([],{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
const day=t=>new Date(t*1000).toLocaleDateString([],{year:"numeric",month:"short",day:"numeric"});
const clock=t=>new Date(t*1000).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"});
const line=(...parts)=>{const text=parts.filter(Boolean).join(" · ");return text?el("div","sub",text):null};
function status(level,text){const d=el("div"),mark={good:"✓",warn:"▲",crit:"✕",wait:"…"}[level];d.append(el("span","dot "+level,mark),document.createTextNode(text));return d}
function table(head,rows){const t=el("table");[head,...rows].forEach((r,j)=>{const tr=el("tr");r.forEach((c,i)=>tr.append(el(j?"td":"th",i?"n":null,c)));t.append(tr)});return t}
const LABEL={online:["good","Online"],offline:["crit","Offline"],waiting:["wait","Waiting"],retired:["wait","Retired"]};

async function getJSON(url,options){
  const r=await fetch(url,Object.assign({cache:"no-store",signal:AbortSignal.timeout(15000)},options));
  if(r.status===401)location.replace("/login");
  if(!r.ok)throw new Error("HTTP "+r.status);
  return r.json()}
const post=url=>getJSON(url,{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});

// The Add a device dialog, also used to bring a retired device back.
const ADD_TEXT={
  mac:"Run this in Terminal on the Mac. It needs Apple's command line tools. Running it on a Mac that is already listed, or was retired, brings it back with its history.",
  linux:"Run this in a Linux terminal as the user who will run Muster. Use the same account to update. Requires systemd, Python 3.9+, curl and OpenSSL.",
  windows:"Run this on the PC in PowerShell opened as administrator. Make sure the PC can reach the server."};
let asked=0,adding={};
function showCommand(){
  const {made,chosen,text,failed}=adding,command=made&&chosen?made.commands[chosen]:null;
  for(const b of $("platforms").children)b.setAttribute("aria-pressed",b.dataset.platform===chosen);
  $("addText").textContent=text||ADD_TEXT[chosen]||"Choose the kind of computer to add.";
  $("command").hidden=!chosen;
  $("command").textContent=failed?"Could not reach the server. Reopen this dialog to try again.":command||"Getting the command…";
  $("expiry").textContent=command?(adding.remove?"This removes local files. Retire the device separately to keep its history.":
    "Sign in at /setup and enter the code shown in the terminal. "+
    (made.signed?"Signed agent updates are automatic.":"This server has no signed release. Updates will be manual.")):"";
  $("copy").disabled=!command;$("copy").textContent="Copy"}
// With a platform (bringing a device back), only that command is offered. Without one, the
// browser's own kind starts selected, as a suggestion: the command may be for another computer.
async function addDevice(heading,text,platform){
  const turn=++asked,suggested=platform?null:suggestPlatform(navigator.userAgent,navigator.maxTouchPoints);
  adding={text,chosen:platform||suggested};
  $("addHeading").textContent=heading||"Add a device";
  $("platforms").hidden=!!platform;
  for(const b of $("platforms").children){
    const mine=b.dataset.platform===suggested;
    b.classList.toggle("suggested",mine);
    b.replaceChildren(({mac:"Mac",windows:"Windows PC",linux:"Linux"})[b.dataset.platform],...(mine?[el("small",null,"Matches this browser")]:[]))}
  showCommand();$("addDialog").showModal();
  try{const made=await getJSON("/api/setup/commands");if(turn!==asked)return;adding.made=made}
  catch(e){console.warn(e);if(turn!==asked)return;adding.failed=true}
  showCommand()}
function uninstallDevice(device){
  ++asked;
  const commands={
    mac:'sh "$HOME/Library/Application Support/Muster/uninstall.sh"',
    linux:'sh "$HOME/.local/share/muster-agent/agent/linux/uninstall.sh"',
    windows:'powershell -NoProfile -ExecutionPolicy Bypass -File "$env:ProgramFiles\\Muster\\uninstall.ps1"'};
  const text=device.kind==="windows"?"Run on this PC in PowerShell as administrator.":
    "Run in Terminal on this device as the user who installed Muster.";
  adding={chosen:device.kind,text,remove:true,made:{commands}};
  $("addHeading").textContent="Uninstall from "+device.name;
  $("platforms").hidden=true;
  showCommand();$("addDialog").showModal()}
for(const b of $("platforms").children)b.onclick=()=>{adding.chosen=b.dataset.platform;showCommand()};
$("copy").onclick=async()=>{try{await navigator.clipboard.writeText($("command").textContent);$("copy").textContent="Copied"}
  catch(e){getSelection().selectAllChildren($("command"));$("copy").textContent="Selected: copy it now"}};
$("done").onclick=()=>$("addDialog").close();
$("add").onclick=()=>addDevice();
