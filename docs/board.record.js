// docs/board.gif, recorded again: the example web board with the scripted demo agent. It seeds a board of its own,
// gives a task with one click, opens the worker's thread, allows what it asks, and waits for the task to be done;
// screenshots on a steady clock, made a GIF by ffmpeg.
//
//   rm -rf examples/.board-demo                                          # a board of its own, beside yours
//   ACPPOOL_EXAMPLE_STATE=$PWD/examples/.board-demo ACPPOOL_EXAMPLE_PORT=8792 python3 examples/web/server.py &
//   (cd docs && npm install --no-save playwright && npx playwright install chromium)
//   node docs/board.record.js                                            # needs ffmpeg; CHROMIUM=<path> uses a browser you have
//
// Stop that board after (its server, then its supervisor: examples/agentd.py on examples/.board-demo).
const { chromium } = require("playwright");
const { execFileSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const BOARD = "http://localhost:8792";
const GIF = path.join(__dirname, "board.gif");
const W = 1280, H = 760, FPS = 12;

async function call(route, body) {
  const r = await fetch(BOARD + route, body ? { method: "POST", headers: { "Content-Type": "application/json", Origin: BOARD }, body: JSON.stringify(body) } : {});
  const out = await r.json();
  if (out.error) throw new Error(`${route}: ${out.error}`);
  return out;
}
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
const until = async (test, what) => { for (let i = 0; i < 120; i++) { if (await test()) return; await sleep(500); } throw new Error(`waited too long for ${what}`); };

// two demo workers, three tasks to do, and one done before, so every group of the work shows
async function seed() {
  if ((await call("/api/state")).workers.length) throw new Error("the board is not empty: start it on a fresh examples/.board-demo");
  await call("/api/join", { kind: "demo", folder: "/tmp" });
  const b = (await call("/api/join", { kind: "demo", folder: "/tmp" })).name;
  const done = await call("/api/task", { action: "add", title: "Set up the project's README" });
  for (const [title, notes] of [["Add a greeting script", "It should take a name and say hello."], ["Fix the failing date test", ""], ["Write a changelog entry for 0.2", ""]])
    await call("/api/task", { action: "add", title, notes });
  await call("/api/act", { worker: b, action: "give", arg: JSON.stringify({ name: done.id }) });
  const worker = async () => (await call("/api/state")).workers.find((w) => w.name === b);
  await until(async () => !!(await worker()).live?.permission, "the seeded job to ask");
  const allow = (await worker()).live.permission.options.find((option) => option.kind === "allow_once");
  if (!allow) throw new Error("the demo worker did not offer one-time approval");
  await call("/api/act", { worker: b, action: "permit", arg: allow.id });
  await until(async () => (await call("/api/state")).tasks.find((t) => t.id === done.id).state === "done", "the seeded job to be done");
}

// a visible cursor, following the mouse, and smaller while it clicks
const CURSOR = `
  const c = document.createElement("div");
  c.style.cssText = "position:fixed;z-index:99999;left:0;top:0;width:18px;height:18px;margin:-9px 0 0 -9px;border-radius:50%;background:rgba(30,30,40,.55);border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.35);pointer-events:none;transition:transform .12s";
  document.addEventListener("mousemove", (e) => { c.style.left = e.clientX + "px"; c.style.top = e.clientY + "px"; }, true);
  document.addEventListener("mousedown", () => { c.style.transform = "scale(.7)"; }, true);
  document.addEventListener("mouseup", () => { c.style.transform = ""; }, true);
  addEventListener("DOMContentLoaded", () => document.body.appendChild(c));`;

async function record(frames) {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
  const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
  await page.addInitScript(CURSOR);
  await page.goto(BOARD);
  await page.getByText("Add a greeting script").waitFor();
  await page.mouse.move(W / 2, H / 2);
  await page.waitForTimeout(800);

  let n = 0, rolling = true;
  const times = [];
  const roll = (async () => {
    const t0 = Date.now();
    while (rolling) {
      const due = t0 + n * (1000 / FPS);
      if (Date.now() < due) await page.waitForTimeout(due - Date.now());
      await page.screenshot({ path: path.join(frames, `f${String(n).padStart(5, "0")}.png`) });
      times.push(Date.now() - t0);
      n++;
    }
  })();

  const glide = async (loc, ms = 700) => { const b = await loc.boundingBox(); await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: Math.round(ms / 16) }); };
  const press = async (loc) => { await glide(loc); await page.waitForTimeout(250); await page.mouse.down(); await page.waitForTimeout(90); await page.mouse.up(); };

  const row = () => page.locator("li", { hasText: "Add a greeting script" });
  await page.waitForTimeout(1600);                                                   // the board: work to do, two workers
  await press(row().getByRole("button", { name: /^Give to/ }));                       // give it, one click
  const holder = row().locator("button", { hasText: /^with |needs approval|asks you/ }).first();
  await holder.waitFor();
  await page.waitForTimeout(900);
  await press(holder);                                                                // open the worker's thread
  const thread = page.locator('section[aria-label$="thread"]');
  const allow = thread.getByRole("button", { name: "Allow" }).first();
  await allow.waitFor({ timeout: 30000 });                                            // its steps stream in, then it asks
  await page.waitForTimeout(2200);
  await press(allow);                                                                 // allow what it asks
  await thread.getByText("Hello from acppool!").first().waitFor({ timeout: 30000 });
  await page.waitForTimeout(800);
  await glide(page.locator("h2", { hasText: "Done" }), 900);                         // and the task is done
  await page.waitForTimeout(2600);

  rolling = false;
  await roll;
  await browser.close();
  // each frame for as long as it was on screen
  const name = (i) => `f${String(i).padStart(5, "0")}.png`;
  fs.writeFileSync(path.join(frames, "frames.txt"), times.map((t, i) => `file '${name(i)}'\nduration ${(((times[i + 1] ?? t + 1000 / FPS) - t) / 1000).toFixed(3)}`).join("\n") + `\nfile '${name(times.length - 1)}'\n`);
  return times.at(-1) / 1000;
}

(async () => {
  await seed();
  const frames = fs.mkdtempSync(path.join(os.tmpdir(), "acppool-gif-"));
  const seconds = await record(frames);
  execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", path.join(frames, "frames.txt"), "-vf",
    "fps=12,scale=1080:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle",
    "-loop", "0", GIF]);
  fs.rmSync(frames, { recursive: true, force: true });
  console.log(`${GIF}: ${seconds.toFixed(1)} s, ${(fs.statSync(GIF).size / 1024).toFixed(0)} KB`);
})().catch((e) => { console.error(e.message || e); process.exit(1); });
