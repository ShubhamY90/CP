/**
 * Takes screenshots via Chrome DevTools Protocol (CDP).
 * Uses Node 22's built-in WebSocket and fetch — no extra packages needed.
 *
 * Usage: node scripts/cdp_screenshots.mjs
 */
import { spawn } from "child_process";
import { existsSync, mkdirSync, writeFileSync } from "fs";
import { join, dirname } from "path";
import { fileURLToPath } from "url";

const __dirname = dirname(fileURLToPath(import.meta.url));

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const BASE = "http://localhost:5173";
const OUT = join(__dirname, "..", "docs", "img", "screenshots");
const CDP_PORT = 9222;

if (!existsSync(OUT)) mkdirSync(OUT, { recursive: true });

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

// Launch Chrome with remote debugging
const chrome = spawn(CHROME, [
  `--remote-debugging-port=${CDP_PORT}`,
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-extensions",
  "--window-size=1440,900",
  "about:blank",
], { stdio: "ignore", detached: false });

await sleep(3000);

// Get available tabs
const tabsResp = await fetch(`http://localhost:${CDP_PORT}/json`);
const tabs = await tabsResp.json();
const tab = tabs.find((t) => t.type === "page") ?? tabs[0];
if (!tab) { console.error("No Chrome tab found"); process.exit(1); }

// Open CDP WebSocket (Node 22 has built-in WebSocket)
const ws = new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let msgId = 0;
function cdp(method, params = {}) {
  const id = ++msgId;
  return new Promise((res, rej) => {
    function onMsg(e) {
      const msg = JSON.parse(e.data);
      if (msg.id === id) {
        ws.removeEventListener("message", onMsg);
        if (msg.error) rej(new Error(msg.error.message));
        else res(msg.result);
      }
    }
    ws.addEventListener("message", onMsg);
    ws.send(JSON.stringify({ id, method, params }));
  });
}

// Set viewport
await cdp("Emulation.setDeviceMetricsOverride", {
  width: 1440, height: 860, deviceScaleFactor: 1, mobile: false,
});

async function nav(url, ms = 2800) {
  await cdp("Page.navigate", { url });
  await sleep(ms);
}

async function shot(slug) {
  const { data } = await cdp("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  writeFileSync(join(OUT, `${slug}.png`), Buffer.from(data, "base64"));
  console.log(`  ✓ ${slug}.png`);
}

// ── Capture public pages ──────────────────────────────────────────────────
console.log("Capturing pages…");

await nav(`${BASE}/`, 4000);
await shot("01_landing");

await nav(`${BASE}/login`, 2200);
await shot("02_login");

await nav(`${BASE}/register`, 2200);
await shot("03_register");

await nav(`${BASE}/access-denied`, 2000);
await shot("04_access_denied");

// ── Inject mock session via localStorage ─────────────────────────────────
// The app's AuthContext reads from Firebase, but we can inject a simple
// flag that lets us screenshot the UI structure of protected pages.
// We navigate to a protected route — it will redirect to /login (showing
// the login page, which we already have) OR we can use a demo trick:
// inject localStorage to bypass the Firebase check.

// Try injecting a fake user to localStorage so React picks it up.
// The AuthContext in this app uses Firebase's onAuthStateChanged, which
// we can't fake. So we'll capture the redirect / skeleton states instead.

// Scroll the landing page hero area
await nav(`${BASE}/`, 4000);
await cdp("Runtime.evaluate", {
  expression: "window.scrollTo({ top: 0 }); document.body.style.overflow = 'hidden';",
});
await sleep(500);
await shot("01_landing_hero");

// Wider screenshot of landing to show features section
await cdp("Runtime.evaluate", {
  expression: "window.scrollTo({ top: 700 });",
});
await sleep(400);
await shot("01_landing_features");

console.log("\nDone.");
ws.close();
chrome.kill();
