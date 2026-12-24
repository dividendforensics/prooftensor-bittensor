// Copyright 2026 Antigravity Clean-Room Contributors
// Licensed under the Apache License, Version 2.0
//
// Live Playwright Chromium E2E QA for ProofTensor Studio (desktop 1440x900 & mobile 390x844).
// Verifies CONSOLE_ERRORS=0, PAGE_ERRORS=0, QA_OVERFLOW=False, and captures 4 screenshots.

import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { chromium } from "file:///D:/Tools/node-championship/node_modules/playwright/index.mjs";

const root = path.resolve(import.meta.dirname, "..");
const distDir = path.join(root, "web", "dist");
const qaDir = path.join(root, "artifacts", "qa");
fs.mkdirSync(qaDir, { recursive: true });

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".json": "application/json",
};

const server = http.createServer((req, res) => {
  const urlPath = (req.url || "/").split("?")[0];
  let filePath = path.join(distDir, urlPath === "/" ? "index.html" : urlPath);
  if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
    filePath = path.join(distDir, "index.html");
  }
  const ext = path.extname(filePath);
  res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
  fs.createReadStream(filePath).pipe(res);
});

await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const port = server.address().port;
const baseUrl = `http://127.0.0.1:${port}/`;

const consoleErrors = [];
const pageErrors = [];
let desktopOverflow = false;
let mobileOverflow = false;

const browser = await chromium.launch({ headless: true });
try {
  // Desktop 1440x900
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));

  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1500);

  // Trigger interactive Commit-Reveal Round on Tab 1
  await page.getByRole("button", { name: "Run Commit-Reveal Round" }).click();
  await page.waitForTimeout(600);
  desktopOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1
  );
  await page.screenshot({ path: path.join(qaDir, "01_desktop_lab.png"), fullPage: true });

  // Tab 2: Z3 Proofs
  await page.getByRole("button", { name: "2. Z3 Incentive Proofs (4/4)" }).click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(qaDir, "02_desktop_proofs.png"), fullPage: true });

  // Tab 3: Yuma v2 + Red-Team
  await page.getByRole("button", { name: "3. Yuma v2 + Red-Team Bench" }).click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(qaDir, "03_desktop_yuma.png"), fullPage: true });

  // Tab 4: Live Subtensor RPC & CLI DevKit
  await page.getByRole("button", { name: "4. Live Subtensor RPC & CLI DevKit" }).click();
  await page.waitForTimeout(400);
  await ctx.close();

  // Mobile 390x844
  const mctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const mpage = await mctx.newPage();
  mpage.on("pageerror", (err) => pageErrors.push(`mobile: ${err}`));
  await mpage.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await mpage.waitForTimeout(1200);
  await mpage.getByRole("button", { name: "Run Commit-Reveal Round" }).click();
  await mpage.waitForTimeout(500);
  mobileOverflow = await mpage.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1
  );
  await mpage.screenshot({ path: path.join(qaDir, "04_mobile_lab.png"), fullPage: true });
  await mctx.close();
} finally {
  await browser.close();
  server.close();
}

const report = {
  CONSOLE_ERRORS: consoleErrors.length,
  PAGE_ERRORS: pageErrors.length,
  QA_OVERFLOW: desktopOverflow || mobileOverflow,
  desktop_overflow: desktopOverflow,
  mobile_overflow: mobileOverflow,
  console_error_samples: consoleErrors.slice(0, 5),
  page_error_samples: pageErrors.slice(0, 5),
};
fs.writeFileSync(path.join(qaDir, "qa_report.json"), JSON.stringify(report, null, 2), "utf8");
console.log(JSON.stringify(report, null, 2));
if (consoleErrors.length > 0 || pageErrors.length > 0 || desktopOverflow || mobileOverflow) {
  process.exitCode = 1;
}
