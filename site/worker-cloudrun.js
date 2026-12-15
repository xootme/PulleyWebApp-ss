// cct-tools-router — routes the tools to Cloud Run, everything else to GreenGeeks.
// The app trusts the forwarding headers only with the X-CCT-Edge secret (edge_proxy.py).
const PULLEYS = 'https://pulley-925396938485.us-central1.run.app';
// Sprocket (SprocketWebApp-ss): its pages use relative URLs, so it lives wholly under
// /tools/sprocket/ and needs none of the root app paths below.
const SPROCKETS = 'https://sprocket-925396938485.us-central1.run.app';
// Gear (GearWebApp-ss): relative URLs too, wholly under /tools/gears/ (its ADR-040).
const GEARS = 'https://gear-925396938485.us-central1.run.app';
// Worm Gear (WormGearWebApp): relative URLs too, wholly under /tools/worm-gears/.
const WORMGEARS = 'https://wormgear-925396938485.us-central1.run.app';
// Bevel Gear (BevelGearWebApp): relative URLs too, wholly under /tools/bevel-gears/.
const BEVELGEARS = 'https://bevelgear-925396938485.us-central1.run.app';
// Planetary Gear (PlanetaryGearWebApp): relative URLs too, wholly under /tools/planetary-gears/.
// Cloud Run's address follows from the service name, so it is right once planetarygear is deployed.
const PLANETARYGEARS = 'https://planetarygear-925396938485.us-central1.run.app';
// Gear, Belt & Chain Planner (GearBeltChainWebApp): relative URLs too, wholly under
// /tools/gear-belt-chain/ (its ADR-014).
const GEARBELTCHAIN = 'https://gearbeltchain-925396938485.us-central1.run.app';
// Printed Bearing Designer (PrintedBearingWebApp): relative URLs too, wholly under
// /tools/printed-bearings/ (its ADR-008, the owner's launch 2026-11-16).
const PRINTEDBEARINGS = 'https://printedbearing-925396938485.us-central1.run.app';
// Motor Mount Designer (MotorMountWebApp): relative URLs too, wholly under /tools/motor-mounts/
// (the owner's "Release and deploy tonight", 2026-12-15). The address follows from the service name.
const MOTORMOUNTS = 'https://motormount-925396938485.us-central1.run.app';
// E-Box Designer's invite-only private test (the owner's "private test go", 2026-12-03): relative
// URLs, wholly under /tools/ebox/. Cloudflare Access (policy "E-Box testers", one-time PIN) guards
// the path, so only invited testers reach ebox-test.
const EBOX_TEST = 'https://ebox-test-925396938485.us-central1.run.app';
// PCB Importer's online library, phase 2 of that test: /tools/pcb-importer/* -> pcbimporter-test
// (deployed 2026-12-09), behind the same Access list as /tools/ebox/.
const PCBIMPORTER_TEST = 'https://pcbimporter-test-925396938485.us-central1.run.app';
// The hosted MCP gateway (Documents\CCT_MCP_Gateway): MCP at /mcp and its OAuth
// at the site's root, so AI apps can connect with cheapcadtools.com alone.
const MCP = 'https://mcp-925396938485.us-central1.run.app';
const MCP_EXACT = ['/mcp', '/authorize', '/token', '/register', '/revoke',
                   '/.well-known/oauth-authorization-server'];

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (MCP_EXACT.includes(path) || path.startsWith('/mcp/')
        || path.startsWith('/.well-known/oauth-protected-resource')) {
      return toApp(request, env, MCP, path, url);
    }
    if (path === '/tools' || path === '/tools/') {
      // tools-hub.onrender.com is retired; the home page lists the tools.
      return Response.redirect(`${url.origin}/`, 301);
    }
    if (path === '/tools/sprocket') {
      // Relative URLs resolve against the trailing slash.
      return Response.redirect(`${url.origin}/tools/sprocket/${url.search}`, 301);
    }
    if (path.startsWith('/tools/sprocket/')) {
      return toApp(request, env, SPROCKETS, path.slice('/tools/sprocket'.length), url);
    }
    if (path === '/tools/gears') {
      return Response.redirect(`${url.origin}/tools/gears/${url.search}`, 301);
    }
    if (path.startsWith('/tools/gears/')) {
      return toApp(request, env, GEARS, path.slice('/tools/gears'.length), url);
    }
    if (path === '/tools/worm-gears') {
      return Response.redirect(`${url.origin}/tools/worm-gears/${url.search}`, 301);
    }
    if (path.startsWith('/tools/worm-gears/')) {
      return toApp(request, env, WORMGEARS, path.slice('/tools/worm-gears'.length), url);
    }
    if (path === '/tools/bevel-gears') {
      return Response.redirect(`${url.origin}/tools/bevel-gears/${url.search}`, 301);
    }
    if (path.startsWith('/tools/bevel-gears/')) {
      return toApp(request, env, BEVELGEARS, path.slice('/tools/bevel-gears'.length), url);
    }
    if (path === '/tools/planetary-gears') {
      return Response.redirect(`${url.origin}/tools/planetary-gears/${url.search}`, 301);
    }
    if (path.startsWith('/tools/planetary-gears/')) {
      return toApp(request, env, PLANETARYGEARS, path.slice('/tools/planetary-gears'.length), url);
    }
    if (path === '/tools/gear-belt-chain') {
      return Response.redirect(`${url.origin}/tools/gear-belt-chain/${url.search}`, 301);
    }
    if (path.startsWith('/tools/gear-belt-chain/')) {
      return toApp(request, env, GEARBELTCHAIN, path.slice('/tools/gear-belt-chain'.length), url);
    }
    if (path === '/tools/printed-bearings') {
      return Response.redirect(`${url.origin}/tools/printed-bearings/${url.search}`, 301);
    }
    if (path.startsWith('/tools/printed-bearings/')) {
      return toApp(request, env, PRINTEDBEARINGS, path.slice('/tools/printed-bearings'.length), url);
    }
    if (path === '/tools/motor-mounts') {
      return Response.redirect(`${url.origin}/tools/motor-mounts/${url.search}`, 301);
    }
    if (path.startsWith('/tools/motor-mounts/')) {
      return toApp(request, env, MOTORMOUNTS, path.slice('/tools/motor-mounts'.length), url);
    }
    if (path === '/tools/ebox') {
      return Response.redirect(`${url.origin}/tools/ebox/${url.search}`, 301);
    }
    if (path.startsWith('/tools/ebox/')) {
      return toApp(request, env, EBOX_TEST, path.slice('/tools/ebox'.length), url);
    }
    if (path === '/tools/pcb-importer') {
      return Response.redirect(`${url.origin}/tools/pcb-importer/${url.search}`, 301);
    }
    if (path.startsWith('/tools/pcb-importer/')) {
      return toApp(request, env, PCBIMPORTER_TEST, path.slice('/tools/pcb-importer'.length), url);
    }
    if (path.startsWith('/tools/pulleys')) {
      return toApp(request, env, PULLEYS, path.slice('/tools/pulleys'.length) || '/', url);
    }
    // The app's own root paths: assets, API, downloads, sign-in and buy pages.
    const appPaths = ['/static/', '/api/', '/download/', '/preview/', '/admin', '/account/'];
    if (appPaths.some(p => path.startsWith(p))) {
      return toApp(request, env, PULLEYS, path, url);
    }
    return fetch(request);                       // GreenGeeks (WordPress)
  },
};

function toApp(request, env, origin, path, url) {
  const target = new URL(origin);
  target.pathname = path;
  target.search = url.search;
  const headers = new Headers(request.headers);
  // Set, not append: whatever the visitor sent in these is discarded.
  headers.set('X-Forwarded-For', request.headers.get('CF-Connecting-IP') || '');
  headers.set('X-Forwarded-Host', url.host);
  headers.set('X-Forwarded-Proto', 'https');
  headers.set('X-CCT-Edge', env.EDGE_SECRET);
  return fetch(target.toString(), {
    method: request.method,
    headers,
    body: ['GET', 'HEAD'].includes(request.method) ? undefined : request.body,
    redirect: 'manual',                        // the app's redirects go to the browser
  });
}
