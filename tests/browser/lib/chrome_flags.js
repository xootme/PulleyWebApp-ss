// The flags every harness's Chrome starts with (tests/browser/*.js). Each harness adds its
// own: its software GL, its profile folder, its window size and the first page.
//
// --disable-component-update: a fresh profile's Chrome fetches its components (through
// Windows' BITS service) every few seconds. On the msi laptop the night's roundtrip_ui froze
// for about 70 s twice, at 23:15 on 2026-11-27 and 2026-12-01, while BITS stopped and
// restarted between those jobs; the page never settled. No harness needs a component
// (the owner's "msi a", 2026-12-02). tests/test_chrome_flags.py checks every harness uses this.
//
// The last three: the freeze came back on 2026-12-02 and 2026-12-07 with component updates off.
// On every failing night Windows logged a refused ImmersiveShellBroker activation (DCOM 10016)
// within a second of Chrome waking. The night's Chrome runs over ssh, outside the desktop
// session. Chrome asks the shell (Windows' virtual-desktop COM interface) whether its window is
// hidden, and it slows a renderer it takes for hidden. These switches stop the window check and
// the slowing (the owner's "chrome flags a", 2026-12-08). Not yet proven against the freeze: it
// shows only at night, so about a week of msi nights will tell. A harness must not add its own
// --disable-features: Chrome keeps only the last one.
const CHROME_FLAGS = [
  '--headless=new',
  '--remote-debugging-port=0',
  '--no-first-run',
  '--disable-component-update',
  '--disable-features=CalculateNativeWinOcclusion',
  '--disable-backgrounding-occluded-windows',
  '--disable-renderer-backgrounding',
];

module.exports = { CHROME_FLAGS };
