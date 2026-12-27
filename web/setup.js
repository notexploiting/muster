"use strict";
const $=id=>document.getElementById(id);
const platforms={mac:"macOS",linux:"Linux",windows:"Windows"};
let code="",action="review",timer;

function draw(result){
  const {state,name,platform,signed,update}=result;
  $("enter").hidden=true;
  $("code").disabled=true;
  $("details").hidden=false;
  $("device").textContent=name;
  $("platform").textContent=platforms[platform];
  $("next").hidden=$("deny").hidden=state!=="review";
  $("step").textContent=state==="review"?"Step 2 of 3":"Step 3 of 3";
  if(state==="review"){
    action="approve";
    $("heading").textContent="Allow this device?";
    $("next").textContent="Connect device";
    $("message").textContent="Only approve an installer you started. This device will report system health and hardware details. "+
      (signed?"Signed agent updates are automatic.":"This server is unsigned. You will need to update the agent manually.");
  }else if(state==="denied"){
    $("heading").textContent="Connection declined";
    $("message").textContent="The installer will stop. Run the command again to start over.";
  }else if(state==="connected"){
    $("heading").textContent="Device connected";
    $("message").textContent="First report received. Agent updates: "+update+".";
    $("dashboard").textContent="Open dashboard";
  }else{
    $("heading").textContent=state==="approved"?"Finishing setup":"Waiting for the first report";
    $("message").textContent="Keep the installer running. You can also check this device in Settings.";
    timer=setTimeout(()=>send("review"),3000);
  }
}

async function send(operation){
  clearTimeout(timer);
  $("next").disabled=$("deny").disabled=true;
  $("error").textContent="";
  try{
    const response=await fetch("/api/setup/"+operation,{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({code}),signal:AbortSignal.timeout(15000)});
    if(response.status===401){location.replace("/setup");return}
    const result=await response.json();
    if(response.status===404){
      $("enter").hidden=false;
      $("details").hidden=$("deny").hidden=true;
      $("code").disabled=$("next").hidden=false;
      $("step").textContent="Step 1 of 3";
      $("heading").textContent="Connect a device";
      $("next").textContent="Review device";
      $("message").textContent="";
      $("code").select();
      action="review";
    }
    if(!response.ok)throw new Error(result.error);
    draw(result);
  }catch(e){
    $("error").textContent=e.message||"Could not reach Muster.";
    if($("enter").hidden){
      action="review";
      $("next").hidden=false;
      $("next").textContent="Check status";
      $("deny").hidden=true;
    }
  }finally{
    $("next").disabled=$("deny").disabled=false;
  }
}
$("pair").onsubmit=e=>{
  e.preventDefault();
  if(!$("enter").hidden)code=$("code").value.toUpperCase().replace(/[-\s]/g,"");
  send(action);
};
$("deny").onclick=()=>send("deny");
