/**
 * Shared plumbing for the STACK-FREE browser suites (stackfree_*.mjs): no Helix service is started or reached.
 *
 *  - startVite(): a private Vite dev server for frontend/ on an OS-assigned free port on 127.0.0.1 (never 5173, never
 *    8080-8093 / 8101-8110), serving the app and the harness page e2e/stackfree/harness.html.
 *  - fakeGateway(context, handler): every request to the gateway origin (VITE_GATEWAY_URL, default localhost:8080) is
 *    answered in the browser by Playwright's router — nothing listens on the gateway's port.
 *  - a tiny check / report helper with the PASS / FAIL lines the other suites print.
 */
import net from "net";
import path from "path";
import { createServer } from "vite";
import { FRONTEND, loadPlaywright, chromePath } from "./e2e_common.mjs";

export const GATEWAY_ORIGIN = "http://localhost:8080";

/** A free TCP port the OS hands out (bind :0, read it, close). */
export function freePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.unref();
    s.on("error", reject);
    s.listen(0, "127.0.0.1", () => {
      const { port } = s.address();
      s.close(() => {
        if ((port >= 8080 && port <= 8093) || (port >= 8101 && port <= 8110) || port === 5173) resolve(freePort());
        else resolve(port);
      });
    });
  });
}

export async function startVite() {
  const port = await freePort();
  const server = await createServer({
    root: FRONTEND, configFile: path.join(FRONTEND, "vite.config.ts"), logLevel: "error", clearScreen: false,
    server: { host: "127.0.0.1", port, strictPort: true, hmr: false },
  });
  await server.listen();
  return { server, base: `http://127.0.0.1:${port}`, port, close: () => server.close() };
}

export async function launchBrowser() {
  const { name, pw } = loadPlaywright();
  const exe = name === "playwright-core" ? chromePath() : undefined;
  return pw.chromium.launch(exe ? { executablePath: exe, headless: true, args: ["--no-sandbox"] } : {});
}

/**
 * Answer every gateway request with `handler(req) -> {status, body?, json?, headers?}` (or undefined for 404).
 * Records each request: [{method, path, auth, actor, body}].
 */
export async function fakeGateway(context, handler) {
  const log = [];
  await context.route((u) => u.origin === GATEWAY_ORIGIN, async (route) => {
    const r = route.request();
    const u = new URL(r.url());
    if (r.method() === "OPTIONS") {
      return route.fulfill({ status: 204, headers: corsHeaders() });
    }
    const h = r.headers();
    const req = { method: r.method(), path: u.pathname, query: u.search, auth: h.authorization ?? null, actor: h["x-actor"] ?? null, body: r.postData() };
    log.push(req);
    const out = (await handler(req)) ?? { status: 404, json: { status: 404, message: `harness: no answer for ${req.method} ${req.path}` } };
    const body = out.json !== undefined ? JSON.stringify(out.json) : (out.body ?? "");
    return route.fulfill({ status: out.status ?? 200, headers: { ...corsHeaders(), "content-type": "application/json", ...(out.headers ?? {}) }, body });
  });
  return log;
}
const corsHeaders = () => ({
  "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
});

export function reporter(title) {
  let pass = 0, fail = 0;
  const failures = [];
  return {
    check(name, cond, detail = "") {
      if (cond) { pass++; console.log(`  PASS  ${name}`); }
      else { fail++; failures.push(name); console.log(`  FAIL  ${name}${detail ? `  — ${String(detail).slice(0, 400)}` : ""}`); }
    },
    section(s) { console.log(`== ${s} ==`); },
    done(min = 1) {
      const total = pass + fail;
      console.log(`\n${title}: ${pass} passed, ${fail} failed (${total} checks; minimum ${min})`);
      return fail === 0 && total >= min;
    },
  };
}

/** Wait until fn() (evaluated in the page) is truthy. */
export const until = (page, fn, arg, timeout = 10000) => page.waitForFunction(fn, arg, { timeout });
