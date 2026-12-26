"use strict";
// Which kind of computer this browser runs on, to suggest in Add a device. Null on phones,
// tablets and anything else, where there is nothing to suggest.
function suggestPlatform(userAgent,touchPoints){
  if(/Mobile|Android|iPhone|iPad|Xbox/.test(userAgent))return null;
  if(/Windows NT/.test(userAgent))return"windows";
  if(/Linux/.test(userAgent)&&!/CrOS/.test(userAgent))return"linux";
  // An iPad can call itself a Mac, but a Mac has no touch screen.
  if(/Macintosh/.test(userAgent)&&!(touchPoints>1))return"mac";
  return null}
if(typeof module!=="undefined")module.exports=suggestPlatform;
