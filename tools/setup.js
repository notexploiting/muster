"use strict";
const $ = id => document.getElementById(id);
const form = $("setup"), fields = form.elements;
const token = location.hash.slice(1);
history.replaceState(null, "", "/");
let step = 0, ticket = null, busy = false;
function group(id, enabled) {
  $(id).hidden = !enabled;
  for (const input of $(id).querySelectorAll("input")) input.disabled = !enabled;
}
function choices() {
  const tail = fields.mode.value === "tailscale";
  group("tail", tail);
  group("registry", tail && !$("source").checked);
  $("privateNote").hidden = tail;
  fields.url.placeholder = tail ? "https://your-server.example.ts.net:8443" : "https://muster.example.com";
  group("monitorFields", fields.monitor.value === "yes");
}
function show(index) {
  step = index;
  $("error").textContent = "";
  [...form.querySelectorAll("fieldset")].forEach((f,i) => f.hidden = f.disabled = i !== step);
  [...document.querySelectorAll("li")].forEach((li,i) => {
    li.classList.toggle("reached", i <= step);
    if(i === step) li.setAttribute("aria-current","step"); else li.removeAttribute("aria-current");
  });
  $("back").hidden = step === 0;
  $("next").textContent = ["Continue","Review settings","Save configuration",""][step];
  form.querySelector("footer").hidden = step === 3;
  if(step === 3) $("privacy").textContent = "Configuration saved. The local setup session has ended.";
  if(step !== 2) {
    $("password").value = "";
    $("saved").checked = false;
    $("copyPassword").textContent = "Copy setup code";
    ticket = null;
  }
  choices();
  const heading = form.querySelectorAll("legend")[step];
  heading.tabIndex = -1;
  heading.focus();
}
async function request(path, body) {
  const response = await fetch(path, {method:"POST",headers:{"Content-Type":"application/json","X-Muster-Setup":token},body:JSON.stringify(body)});
  const result = await response.json();
  if(!response.ok) throw new Error(result);
  return result;
}
function row(key,value) {
  const dt = document.createElement("dt"), dd = document.createElement("dd");
  dt.textContent = key;
  dd.textContent = value;
  $("summary").append(dt,dd);
}
function review(data, result) {
  ticket = result.ticket;
  $("summary").replaceChildren();
  row("Connection",data.mode === "tailscale" ? "Tailscale" : "Private reverse proxy");
  row("Dashboard",result.url);
  if(data.mode === "tailscale") {
    row("Tailscale login",data.owner);
    row("Image",data.image === "muster:local" ? "Build from this checkout" : data.image);
  }
  row("Server monitoring",data.monitor === "yes" ? data.name : "Off");
  if(data.monitor === "yes") row("Speed tests",Number(data.hours) ? "Every "+data.hours+" hours" : "Off");
  $("credential").hidden = !result.password;
  $("saved").required = !!result.password;
  $("password").value = result.password || "";
  $("destination").textContent = result.url;
  $("nextSteps").textContent = result.password ?
    "Forward HTTPS to 127.0.0.1 on port 8787 with your reverse proxy. Open the dashboard and enter the setup code to create your administrator account." :
    data.image === "muster:local" ? "The server will build the checked-out release. Sign in with Tailscale." :
    "Use a public image or append your GitHub username to the command for a private image. Sign in with Tailscale.";
  show(2);
}
form.onchange = choices;
$("back").onclick = () => { if(!busy) show(step-1); };
form.onsubmit = async event => {
  event.preventDefault();
  if(busy || step === 3) return;
  if(step === 0) { show(1); return; }
  busy = $("next").disabled = $("back").disabled = true;
  try {
    if(step === 1) {
      const data = Object.fromEntries([...form.querySelectorAll("input[name]")].filter(i=>i.type!=="radio"||i.checked).map(i=>[i.name,i.value]));
      if(data.mode === "tailscale" && $("source").checked) data.image = "muster:local";
      review(data, await request("/review", data));
    } else {
      await request("/save", {ticket});
      show(3);
    }
  } catch(error) {
    $("error").textContent = error instanceof TypeError ? "Setup is unavailable. Check the terminal and restart setup if needed." : error.message;
  } finally {
    busy = $("next").disabled = $("back").disabled = false;
  }
};
for (const [button,value] of [["copyPassword","password"],["copyCommand","command"]]) {
  $(button).onclick = async () => {
    try {
      await navigator.clipboard.writeText($(value).value || $(value).textContent);
      $(button).textContent = "Copied";
    } catch { $("error").textContent = "Select the text and copy it manually."; }
  };
}
show(0);
if(!token) $("error").textContent = "Reopen the complete link printed by the setup command.";
