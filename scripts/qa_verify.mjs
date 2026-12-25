// Playwright Chromium QA verification for ProofTensor Track 2 Web DevKit.
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { chromium } from "file:///D:/Tools/node-championship/node_modules/playwright/index.mjs";

const root = path.resolve(import.meta.dirname, "..");
const distDir = path.join(root, "dist");
const webDist = fs.existsSync(distDir) ? distDir : path.join(root, "web", "dist");
const qaDir = path.join(root, "artifacts", "qa");
fs.mkdirSync(qaDir, { recursive: true });

const mime = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".jpg": "image/jpeg",
  ".png": "image/png",
  ".svg": "image/svg+xml",
};

const srv = http.createServer((req, res) => {
  const urlPath = (req.url || "/").split("?")[0];
  const filePath = path.join(webDist, urlPath === "/" ? "index.html" : urlPath);
  if (fs.existsSync(filePath) && fs.statSync(filePath).isFile()) {
    res.writeHead(200, { "Content-Type": mime[path.extname(filePath)] || "application/octet-stream" });
    fs.createReadStream(filePath).pipe(res);
  } else {
    res.writeHead(404);
    res.end("not found");
  }
});

await new Promise((r) => srv.listen(0, "127.0.0.1", r));
const port = srv.address().port;
const baseUrl = `http://127.0.0.1:${port}/`;

const consoleErrors = [];
const pageErrors = [];
let desktopOverflow = false;
let mobileOverflow = false;
let overlapIssues = [];

async function checkOverlap(page, label) {
  return page.evaluate((tag) => {
    const issues = [];
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 1 && r.height > 1 && cs.display !== "none" && cs.visibility !== "hidden";
    };
    const rectsOverlap = (a, b) =>
      Math.min(a.right, b.right) - Math.max(a.left, b.left) > 2 &&
      Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2;
    const btns = Array.from(document.querySelectorAll("nav button, .tabs button, .controls button")).filter(visible);
    for (let i = 0; i < btns.length; i++) {
      for (let j = i + 1; j < btns.length; j++) {
        if (rectsOverlap(btns[i].getBoundingClientRect(), btns[j].getBoundingClientRect())) {
          issues.push(`${tag}:btn(${btns[i].textContent?.trim()})x(${btns[j].textContent?.trim()})`);
        }
      }
    }
    const blocks = Array.from(document.querySelectorAll("header, nav, section, footer")).filter(visible);
    for (let i = 0; i < blocks.length; i++) {
      for (let j = i + 1; j < blocks.length; j++) {
        if (blocks[i].contains(blocks[j]) || blocks[j].contains(blocks[i])) continue;
        if (rectsOverlap(blocks[i].getBoundingClientRect(), blocks[j].getBoundingClientRect())) {
          issues.push(`${tag}:block(${blocks[i].tagName})x(${blocks[j].tagName})`);
        }
      }
    }
    return issues;
  }, label);
}

const browser = await chromium.launch({ headless: true });
try {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => pageErrors.push(`desktop: ${e}`));
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1000);
  desktopOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  overlapIssues.push(...(await checkOverlap(page, "desktop_replay")));
  await page.screenshot({ path: path.join(qaDir, "01_desktop_replay.png"), fullPage: true });

  await page.getByRole("button", { name: "2. Config Linter" }).click();
  await page.waitForTimeout(400);
  overlapIssues.push(...(await checkOverlap(page, "desktop_lint")));
  await page.screenshot({ path: path.join(qaDir, "02_desktop_lint.png"), fullPage: true });

  await page.getByRole("button", { name: /3\. What-If/ }).click();
  await page.waitForTimeout(400);
  overlapIssues.push(...(await checkOverlap(page, "desktop_whatif")));
  await page.screenshot({ path: path.join(qaDir, "03_desktop_whatif.png"), fullPage: true });

  await page.getByRole("button", { name: /4\. CLI Quickstart/ }).click();
  await page.waitForTimeout(300);
  overlapIssues.push(...(await checkOverlap(page, "desktop_cli")));
  await ctx.close();

  const mctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const mpage = await mctx.newPage();
  mpage.on("pageerror", (e) => pageErrors.push(`mobile: ${e}`));
  await mpage.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await mpage.waitForTimeout(1000);
  mobileOverflow = await mpage.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  overlapIssues.push(...(await checkOverlap(mpage, "mobile_replay")));
  await mpage.screenshot({ path: path.join(qaDir, "04_mobile_replay.png"), fullPage: true });
  await mctx.close();
} finally {
  await browser.close();
  srv.close();
}

const report = {
  CONSOLE_ERRORS: consoleErrors.length,
  PAGE_ERRORS: pageErrors.length,
  QA_OVERFLOW: desktopOverflow || mobileOverflow,
  QA_OVERLAP_COUNT: overlapIssues.length,
  overlap_issues: overlapIssues.slice(0, 10),
  desktop_overflow: desktopOverflow,
  mobile_overflow: mobileOverflow,
  console_error_samples: consoleErrors.slice(0, 5),
  page_error_samples: pageErrors.slice(0, 5),
};
console.log(JSON.stringify(report, null, 2));
if (report.CONSOLE_ERRORS > 0 || report.PAGE_ERRORS > 0 || report.QA_OVERFLOW || report.QA_OVERLAP_COUNT > 0) {
  process.exit(1);
}
