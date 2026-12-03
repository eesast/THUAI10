// Browser verification against an isolated, temporary portal. No live accounts.
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawn, spawnSync } from "node:child_process";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../logic/mujoco");
const output = path.join(root, "artifacts", "team_validation", "browser-" + Date.now());
await fs.mkdir(output, { recursive: true });
const validation = JSON.parse(
    await fs.readFile(path.join(root, "artifacts/team_validation/latest.json"), "utf8"),
);
const capacity = JSON.parse(
    await fs.readFile(path.join(root, "artifacts/team_validation/capacity-1.json"), "utf8"),
);
if (capacity.data === validation.data && capacity.scorecard_verified)
    validation.practice = capacity.job;
const python = process.env.ARENA_PYTHON || path.join(root, ".venv", "Scripts", "python.exe");
const port = 8768;
const url = `http://127.0.0.1:${port}`;
const server = spawn(
    python,
    [
        "-c",
        "import sys;from pathlib import Path;import uvicorn;from embodied_arena.platform.app import create_app;from embodied_arena.platform.settings import Settings;uvicorn.run(create_app(Settings(data=Path(sys.argv[1]),workers=False)),host='127.0.0.1',port=8768,proxy_headers=False)",
        validation.data,
    ],
    { cwd: root, windowsHide: true, stdio: ["ignore", "ignore", "pipe"] },
);
let serverErrors = "";
server.stderr.on("data", (x) => {
    serverErrors = (serverErrors + x.toString()).slice(-20000);
});
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const checks = [],
    errors = [];
let browser, ws, debugCommand;
let sequence = 0;
const pending = new Map();
const password = "browser-validation-only";
function assert(test, label) {
    if (!test) throw new Error(label);
    checks.push(label);
    console.log(label);
}
try {
    for (let i = 0; i < 40; i++) {
        try {
            if ((await fetch(url + "/api/status")).ok) break;
        } catch {}
        await pause(250);
    }
    browser = spawn(
        "C:/Program Files/Google/Chrome/Application/chrome.exe",
        [
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--remote-debugging-port=0",
            `--user-data-dir=${path.join(output, "chrome-profile")}`,
            "about:blank",
        ],
        { windowsHide: true, stdio: ["ignore", "ignore", "pipe"] },
    );
    const endpoint = await new Promise((resolve, reject) => {
        let logs = "";
        const timer = setTimeout(() => reject(new Error("Browser startup timeout")), 15000);
        browser.once("error", reject);
        browser.stderr.on("data", (chunk) => {
            logs += chunk.toString();
            const m = logs.match(/DevTools listening on (ws:\/\/[^\s]+)/);
            if (m) {
                clearTimeout(timer);
                resolve(m[1]);
            }
        });
    });
    ws = new WebSocket(endpoint);
    await new Promise((resolve, reject) => {
        ws.addEventListener("open", resolve, { once: true });
        ws.addEventListener("error", reject, { once: true });
    });
    ws.addEventListener("message", (event) => {
        const m = JSON.parse(event.data);
        if (m.method === "Runtime.exceptionThrown")
            errors.push(
                m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text,
            );
        if (m.id && pending.has(m.id)) {
            const item = pending.get(m.id);
            pending.delete(m.id);
            clearTimeout(item.timer);
            m.error ? item.reject(new Error(JSON.stringify(m.error))) : item.resolve(m.result);
        }
    });
    function send(method, params = {}, sessionId) {
        const id = ++sequence;
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => {
                pending.delete(id);
                reject(new Error("CDP timeout: " + method));
            }, 15000);
            pending.set(id, { resolve, reject, timer });
            ws.send(
                JSON.stringify({
                    id,
                    method,
                    params,
                    ...(sessionId ? { sessionId } : {}),
                }),
            );
        });
    }
    const { browserContextId } = await send("Target.createBrowserContext", {
        disposeOnDetach: true,
    });
    const { targetId } = await send("Target.createTarget", {
        url: "about:blank",
        browserContextId,
    });
    const { sessionId } = await send("Target.attachToTarget", {
        targetId,
        flatten: true,
    });
    const command = (method, params) => send(method, params, sessionId);
    debugCommand = command;
    await command("Page.enable");
    await command("Runtime.enable");
    await command("DOM.enable");
    await command("Emulation.setDeviceMetricsOverride", {
        width: 1440,
        height: 1080,
        deviceScaleFactor: 1,
        mobile: false,
    });
    await command("Page.navigate", { url });
    async function evaluate(expression) {
        const result = await command("Runtime.evaluate", {
            expression,
            returnByValue: true,
            awaitPromise: true,
        });
        if (result.exceptionDetails)
            throw new Error(
                result.exceptionDetails.exception?.description || result.exceptionDetails.text,
            );
        return result.result.value;
    }
    const js = (code) => evaluate(`(()=>{const q=s=>document.querySelector(s);${code}})()`);
    async function until(expression, label, timeout = 60000) {
        const end = Date.now() + timeout;
        while (Date.now() < end) {
            if (await evaluate(expression)) {
                checks.push(label);
                console.log(label);
                return;
            }
            await pause(300);
        }
        throw new Error("Timed out: " + label);
    }
    async function screenshot(name, fullPage = true) {
        const shot = await command("Page.captureScreenshot", {
            format: "png",
            captureBeyondViewport: fullPage,
        });
        await fs.writeFile(path.join(output, name + ".png"), Buffer.from(shot.data, "base64"));
    }
    async function click(selector) {
        await js(
            `const e=q(${JSON.stringify(selector)});if(!e)throw new Error('Missing element '+${JSON.stringify(selector)});e.click();`,
        );
    }
    async function fields(values) {
        await js(
            Object.entries(values)
                .map(
                    ([selector, value]) =>
                        `q(${JSON.stringify(selector)}).value=${JSON.stringify(value)};`,
                )
                .join(""),
        );
    }
    async function submit(id) {
        await js(`q(${JSON.stringify("#" + id)}).requestSubmit();`);
    }

    await until("Boolean(document.querySelector('#auth-form'))", "Login page loads");
    await fields({ "[name=username]": "team_admin", "[name=password]": "team-validation-only" });
    await submit("auth-form");
    await until(
        "Boolean(document.querySelector('[data-view=admin]'))",
        "Administrator logs in through the actual website",
    );
    await command("Page.navigate", { url: url + "/arena" });
    await until(
        "document.querySelector('#team-jobs')?.textContent.includes('已完成')",
        "Four-team workbench loads real completed MuJoCo matches",
    );
    assert(
        await evaluate("!document.querySelector('#admin-panel').hidden"),
        "Administrator can access four-team schedule controls",
    );
    assert(
        await evaluate("document.querySelectorAll('[name=team]').length === 4"),
        "Schedule offers exactly four registered eligible teams",
    );
    await click(`[data-review="${validation.practice}"]`);
    await until(
        "!document.querySelector('#review-panel').hidden",
        "Official score calculator opens on a real completed match",
    );
    assert(
        await evaluate("document.querySelector('#score-verdict').textContent.includes('核算通过')"),
        "Event-ledger score verification is displayed",
    );
    assert(
        await evaluate("document.querySelector('#score-table tbody').children.length === 4"),
        "Score breakdown has all four teams",
    );
    assert(
        await evaluate("document.querySelector('#city-progress').textContent.includes('扣30')"),
        "Common failure and all-team penalty are clearly explained",
    );
    await until(
        "document.querySelector('#team-replay').naturalWidth>0",
        "Actual eight-machine MuJoCo replay image renders",
    );
    await click("#play");
    await until(
        "Number(document.querySelector('#team-slider').value)>0",
        "Replay playback advances the real timeline",
    );
    assert(
        await evaluate("document.querySelectorAll('#route-map polyline').length===8"),
        "Eight robot routes are plotted for tactical review",
    );
    assert(
        await evaluate(
            "document.querySelectorAll('#tactical-summary table:first-child tbody tr').length===8",
        ),
        "Measured tactical summary contains all eight robots",
    );
    assert(
        await evaluate("document.querySelectorAll('#score-timeline [data-seek]').length>=4"),
        "Penalty events are linked to replay timestamps",
    );
    await click("#rules-button");
    await until(
        "document.querySelector('#rules-text').textContent.includes('正式规则 v2.4')",
        "Formal 2.4 story and rules are available in the website",
    );
    await evaluate("document.querySelector('#rules-panel').hidden=true");
    for (const width of [1440, 1024, 390, 320]) {
        await command("Emulation.setDeviceMetricsOverride", {
            width,
            height: 1100,
            deviceScaleFactor: 1,
            mobile: false,
        });
        assert(
            await evaluate("document.documentElement.scrollWidth<=innerWidth+1"),
            `${width}px team workbench fits the screen`,
        );
    }
    await screenshot("team-mobile");
    await command("Emulation.setDeviceMetricsOverride", {
        width: 1440,
        height: 1080,
        deviceScaleFactor: 1,
        mobile: false,
    });
    await screenshot("team-desktop");
    await evaluate(
        "document.querySelectorAll('#review-panel details').forEach(e=>e.open=true);document.querySelector('#review-panel').scrollIntoView()",
    );
    await screenshot("score-replay", false);
    await evaluate("document.querySelector('#route-map').scrollIntoView()");
    await screenshot("route-resources", false);
    await click(`[data-log="${validation.practice}"]`);
    await until(
        "!document.querySelector('#log-panel').hidden && document.querySelector('#team-log').textContent.length>0",
        "Own policy logs open in the dedicated review panel",
    );
    await evaluate(`fetch('/api/logout',{method:'POST',headers:{'X-CSRF-Token':me.csrf}})`);
    await click("#refresh");
    await until(
        "document.querySelector('#identity').textContent==='请重新登录' && document.querySelector('#review-panel').hidden && document.querySelector('#log-panel').hidden && !document.querySelector('#team-log').textContent && !document.querySelector('#score-table').textContent",
        "Expired session clears private review content and logs",
    );
    assert(errors.length === 0, "No browser JavaScript exceptions observed");
    const report = {
        passed: checks.length,
        checks,
        errors,
        output,
        job: validation.practice,
        scope: "Actual team workbench against real disposable MuJoCo results",
    };
    await fs.writeFile(
        path.join(root, "artifacts/team_validation/browser.json"),
        JSON.stringify(report, null, 2),
    );
    console.log(JSON.stringify({ passed: checks.length, output }));
} catch (error) {
    let page;
    if (debugCommand) {
        page = await debugCommand("Runtime.evaluate", {
            expression:
                "({url:location.href,text:document.body?.innerText,html:document.documentElement.outerHTML.slice(0,3000)})",
            returnByValue: true,
        }).catch(() => null);
        const shot = await debugCommand("Page.captureScreenshot", {
            format: "png",
            captureBeyondViewport: true,
        }).catch(() => null);
        if (shot)
            await fs.writeFile(path.join(output, "failure.png"), Buffer.from(shot.data, "base64"));
    }
    await fs.writeFile(
        path.join(output, "failure.json"),
        JSON.stringify({ checks, errors, error: String(error), serverErrors, page }, null, 2),
    );
    console.error(error);
    process.exitCode = 1;
} finally {
    for (const p of pending.values()) clearTimeout(p.timer);
    ws?.close();
    browser?.kill();
    server.kill();
}
