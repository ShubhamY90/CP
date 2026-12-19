/**
 * Captures screenshots of ClaimPilot pages using Chrome headless (--headless=new).
 * Run from project root: node scripts/take_screenshots.mjs
 *
 * Requires Chrome at the default Windows path.
 * Output: docs/img/screenshots/<name>.png
 */
import { execSync, spawn } from "child_process";
import { existsSync, mkdirSync } from "fs";
import { join } from "path";

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const BASE = "http://localhost:5173";
const OUT = join(import.meta.dirname, "..", "docs", "img", "screenshots");

if (!existsSync(OUT)) mkdirSync(OUT, { recursive: true });

/** Use Chrome's --screenshot flag to capture a single URL. */
async function shot(slug, path, { width = 1440, height = 860, delay = 2000 } = {}) {
  const file = join(OUT, `${slug}.png`);
  const url = `${BASE}${path}`;
  console.log(`  capturing ${slug} → ${url}`);

  return new Promise((resolve, reject) => {
    const args = [
      "--headless=new",
      "--no-sandbox",
      "--disable-gpu",
      "--disable-dev-shm-usage",
      `--window-size=${width},${height}`,
      `--screenshot=${file}`,
      `--virtual-time-budget=${delay}`,
      "--hide-scrollbars",
      url,
    ];
    const proc = spawn(CHROME, args, { stdio: "pipe" });
    proc.on("close", (code) => {
      if (existsSync(file)) { console.log(`    ✓ ${slug}.png`); resolve(file); }
      else { console.warn(`    ✗ ${slug} failed (exit ${code})`); resolve(null); }
    });
    proc.on("error", reject);
  });
}

const pages = [
  ["01_landing",        "/",                       { delay: 3000 }],
  ["02_login",          "/login",                  {}],
  ["03_register",       "/register",               {}],
];

console.log("Taking screenshots…");
for (const [slug, path, opts] of pages) {
  await shot(slug, path, opts);
}
console.log("Done. Files in docs/img/screenshots/");
