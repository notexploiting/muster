"""Check chart values and refresh behaviour without a browser."""
import shutil, subprocess, unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "web" / "timeline.js"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "needs node")
class TimelineScriptTest(unittest.TestCase):
    def test_battery_trends_and_device_switch(self):
        code = SCRIPT.read_text() + """
const assert=require("node:assert/strict"),num=Number.isFinite;
const el=()=>({append(){}}),line=text=>text;
let chart;
function plot(options){chart=options;return {graph:{},readout:options.summary}}
const first={at:86400,capacity:99,cycles:0},last={at:259200,capacity:97,cycles:2};
assert.match(batteryHealth([first])[1],/second day/);
assert.match(batteryHealth([{...first,capacity:null}])[1],/unavailable/);
batteryHealth([first,{at:172800,capacity:null,cycles:1},last]);
assert.match(chart.summary,/Down 2 percentage points/);
assert.deepEqual(chart.lines[0].points,[[86400,99],[259200,97]]);
assert.match(chart.describe(86400),/0 cycles/);
batteryHealth([first,{...last,capacity:100}]);
assert.match(chart.summary,/Up 1 percentage point since/);
let device={id:"a",sections:{}},resolve;
const chosenDevice=()=>device,getJSON=()=>new Promise(done=>{resolve=done});
(async()=>{
  const pending=loadTimeline();
  device={id:"b",sections:{}};
  resolve({events:[],battery:[first]});
  await pending;
  assert.equal(timeline,null);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
