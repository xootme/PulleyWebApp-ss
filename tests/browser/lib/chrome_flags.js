// The flags every harness's Chrome starts with (tests/browser/*.js). Each harness adds its
// own: its software GL, its profile folder, its window size and the first page.
//
// --disable-component-update: a fresh profile's Chrome fetches its components (through
// Windows' BITS service) every few seconds. On the msi laptop the night's roundtrip_ui froze
// for about 70 s twice, at 23:15 on 2026-11-27 and 2026-12-01, while BITS stopped and
// restarted between those jobs; the page never settled. No harness needs a component
// (the owner's "msi a", 2026-12-02). tests/test_chrome_flags.py checks every harness uses this.
const CHROME_FLAGS = [
  '--headless=new',
  '--remote-debugging-port=0',
  '--no-first-run',
  '--disable-component-update',
];

module.exports = { CHROME_FLAGS };
