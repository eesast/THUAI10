"use strict";

function tournamentBoardsHTML() {
    const rows = state.tournaments || [];
    return rows
        .map(
            (t) =>
                `<section class="panel stack"><div class="row between"><h2>${esc(t.name)}</h2><span class="badge ${t.published ? "good" : "wait"}">${t.published ? "总榜已发布" : "验收与比赛进行中"}</span></div><p>${t.scene === "cyber_city" ? "城市检索" : "房间检索"} · ${t.rounds} 组布局 · 每组交换出生位置 · 已完成 ${t.standings.completed}/${t.standings.total} 场</p><p class="small muted">${esc(t.standings.rule)}</p><div class="table-wrap"><table class="table"><thead><tr><th>排名</th><th>选手 / 版本</th><th>积分</th><th>胜 / 平 / 负</th><th>任务净分</th><th>任务总分</th></tr></thead><tbody>${t.standings.rows.map((r) => `<tr><td>${r.rank}</td><td>${esc(r.username)} / V${String(r.revision).padStart(3, "0")}</td><td>${r.points}</td><td>${r.wins} / ${r.draws} / ${r.losses}</td><td>${r.score_difference}</td><td>${r.task_score}</td></tr>`).join("")}</tbody></table></div>${state.me.role === "admin" && !t.published ? `<button class="button primary" type="button" data-tournament-publish="${t.id}" ${t.standings.completed !== t.standings.total ? "disabled" : ""}>发布赛事总榜与回放</button>` : ""}</section>`,
        )
        .join("");
}
function leagueHTML() {
    const boards = tournamentBoardsHTML();
    const form =
        state.me.role === "admin"
            ? `<section class="panel stack"><h2>创建公平循环赛</h2><p class="muted">每组选手使用相同布局进行两场比赛，交换出生位置。创建后固定所有参赛版本，并立即进入比赛模式，取消练习与检查、禁止上传。</p><form id="tournament-form" class="stack"><label class="field">赛事名称<input class="input" name="name" maxlength="60" required></label><div class="split"><label class="field">重复布局数<input class="input" name="rounds" type="number" min="1" max="5" value="2" required></label><label class="field">每局仿真秒数<input class="input" name="duration" type="number" min="1" max="120" value="60" required></label></div><label class="field">场景<select class="input" name="scene"><option value="cyber_city">城市检索</option><option value="room">房间检索</option></select></label><fieldset><legend>已报名选手（至少两人，必须使用同一环境）</legend>${state.entries.map((e) => `<label class="check-row"><input type="checkbox" name="entrant" value="${e.user_id}"> ${esc(e.username)} / ${version(e)}</label>`).join("") || "<p>暂无报名选手</p>"}</fieldset><button class="button primary" type="submit">生成赛程并开始比赛模式</button><p id="tournament-error" class="form-error" role="alert" hidden></p></form></section>`
            : "";
    return (
        heading("赛事与总排行榜", "多布局、交换出生位置，以固定版本比较策略表现。") +
        `<div class="stack" id="league-content">${form}<div class="stack" id="tournament-boards">${boards || empty("暂无已发布赛事", "管理员完成全部场次并发布后，可在这里查看总榜。")}</div></div>`
    );
}

function starterHTML() {
    return `<section class="panel stack section-space"><span class="step-label">从可运行的机器人开始</span><h2>G1 入门行走包</h2><p>包含固定开源行走权重、29 关节适配和简单深度避障。前两秒站立，再按配置行走；可将 speed 设为 0 测试站立。搜索、瞄准和自主起身由选手继续实现。</p><a class="button primary" href="/api/template?kind=walking">下载行走与避障示例</a><p class="small muted">离线权重与上游许可随包提供。接口检查通过后，建议先做房间练习。</p></section>`;
}

function runtimeHTML() {
    const data = state.runtimes || { published: [], profiles: [] };
    return `<section class="panel stack section-space"><h2>模型运行环境</h2><p>选手在 submission.json 中选择已发布的环境。双方环境一致才能比赛，环境镜像固定后不覆盖。</p>${data.published.map((r) => `<div class="row between"><code>${esc(r.id)}</code>${r.id === "arena-python-v2" ? ' <span class="badge good">安全更新环境</span>' : ""}<span class="badge neutral">${r.gpu ? "GPU" : "CPU"}</span><span class="small muted">${esc(r.status)}</span><a class="button ghost" href="/api/template?kind=walking&environment=${encodeURIComponent(r.id)}">下载该环境示例</a></div>`).join("")}${
        state.me.role === "admin"
            ? `<form id="runtime-form" class="stack"><label class="field">准备新的推理环境<select class="input" name="environment">${data.profiles
                  .filter((p) => !data.published.some((r) => r.id === p.id && r.image_id))
                  .map(
                      (p) =>
                          `<option value="${p.id}">${esc(p.id)}${p.recommended ? "（推荐）" : ""} · ${p.gpu ? "需要 NVIDIA GPU" : "CPU"}</option>`,
                  )
                  .join(
                      "",
                  )}</select></label><button class="button" type="submit" ${data.building ? "disabled" : ""}>${data.building ? "正在准备 " + esc(data.building) : "构建、验证并发布环境"}</button><p class="small muted">PyTorch 和 CUDA 环境首次下载较大。GPU 环境必须实际执行设备推理后才能发布；显存目前不提供硬配额。</p><p id="runtime-error" class="form-error" role="alert" ${data.error ? "" : "hidden"}>${esc(data.error || "")}</p></form>`
            : ""
    }</section>`;
}

function runRowsHTML(data = state.runResults || {}) {
    const rows = data.rows || [];
    return `<p class="small muted">共 ${data.total || 0} 条 · 第 ${data.page || 1} 页，每页 50 条</p><div class="table-wrap"><table class="table"><thead><tr><th>场次 / 类型</th><th>尝试</th><th>状态 / 原因</th><th>心跳 / 时间</th><th>操作</th></tr></thead><tbody>${rows.map((r) => `<tr><td><span class="mono">${esc(r.job_id.slice(0, 8))}</span> · ${esc(r.kind)}</td><td>${r.number || "未启动"}</td><td>${statusBadge(r.state || r.job_state)}<div class="small">${esc(r.reason || "—")}</div></td><td class="small">${date(r.heartbeat || r.started)}</td><td><button class="button ghost" type="button" data-attempts="${r.job_id}">记录与日志</button>${["queued", "waiting_node", "preparing", "running"].includes(r.job_state) ? `<button class="button" type="button" data-terminate="${r.job_id}">终止</button>` : ""}</td></tr>`).join("")}</tbody></table></div><div class="row"><button class="button" type="button" data-runs-page="${Math.max(1, (data.page || 1) - 1)}" ${(data.page || 1) <= 1 ? "disabled" : ""}>上一页</button><button class="button" type="button" data-runs-page="${(data.page || 1) + 1}" ${(data.page || 1) * 50 >= (data.total || 0) ? "disabled" : ""}>下一页</button></div>`;
}
function operationsHTML() {
    const o = state.operations || {},
        perf = o.performance || {},
        security = o.security || {},
        filter = state.runFilters || {};
    const backups = state.backups || [];
    const locked = state.env?.competition_mode;
    return (
        heading("后台维护", "完整备份、恢复演练、运行监控与安全检查。") +
        `<div class="stack" id="operations-content">
    <section class="panel stack"><h2>运行状态</h2><p>调度器：${o.scheduler?.thread_alive ? "运行中" : "未启动"} · 最近心跳 ${date(o.scheduler?.heartbeat)} · ${o.scheduler?.cleanup_pending ? "正在释放资源" : "资源清理正常"}</p><p>可用磁盘 ${o.free_gb ?? "—"} GB · 轨迹与回放 ${((o.artifact_bytes || 0) / 1024 ** 2).toFixed(1)} MB</p><p class="small">${
        Object.entries(o.queue || {})
            .map(([k, v]) => `${esc(labels[k] || k)} ${v}`)
            .join(" · ") || "暂无场次"
    }</p>${o.scheduler?.last_error ? `<p class="form-error">${esc(o.scheduler.last_error)}</p>` : ""}</section>
    <section class="panel stack"><h2>备份与恢复演练</h2><p>最近成功备份：${date(o.last_backup)} · 最近恢复演练：${date(o.last_drill?.finished)} ${o.last_drill?.verified ? "通过" : ""}</p><p>备份包含数据库、提交原包和已结束场次的轨迹、回放、日志，保留最近 ${o.backup_keep || 7} 份。恢复演练会在临时目录检查产物与账号，再清理演练副本。</p><div class="row"><button class="button primary" type="button" data-release-action="backup" ${locked ? "disabled" : ""}>立即完整备份</button><button class="button" type="button" data-release-action="maintenance" ${locked ? "disabled" : ""}>到期清理</button></div><div class="table-wrap"><table class="table"><thead><tr><th>快照</th><th>文件 / 大小</th><th>状态</th><th>操作</th></tr></thead><tbody>${backups.map((b) => `<tr><td>${esc(b.name)}</td><td>${b.artifacts || 0} 项产物 · ${((b.bytes || 0) / 1024 ** 2).toFixed(1)} MB</td><td>${b.complete ? "完整" : "未完成"}</td><td><button class="button" type="button" data-drill="${b.name}" ${!b.complete || locked ? "disabled" : ""}>恢复演练</button></td></tr>`).join("")}</tbody></table></div><p class="small muted">备份保存在本机；需要时可另外复制到其他磁盘。恢复只写入新目录。</p><p id="drill-result" role="status"></p></section>
    <section class="panel stack"><h2>运行记录筛选</h2><form id="runs-filter-form" class="stack"><div class="split"><label class="field">场次状态<select class="input" name="state"><option value="">全部</option>${["queued", "waiting_node", "preparing", "running", "completed", "failed", "cancelled"].map((k) => `<option value="${k}" ${filter.state === k ? "selected" : ""}>${esc(labels[k] || k)}</option>`).join("")}</select></label><label class="field">类型<select class="input" name="kind"><option value="">全部</option>${["official", "practice", "check"].map((k) => `<option value="${k}" ${filter.kind === k ? "selected" : ""}>${esc({ official: "正式比赛", practice: "练习", check: "检查" }[k])}</option>`).join("")}</select></label></div><div class="split"><label class="field">赛事<select class="input" name="tournament_id"><option value="">全部</option>${(state.tournaments || []).map((t) => `<option value="${t.id}" ${filter.tournament_id === t.id ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></label><label class="field">提交版本<select class="input" name="submission_id"><option value="">全部</option>${state.submissions.map((v) => `<option value="${v.id}" ${filter.submission_id === v.id ? "selected" : ""}>${esc(v.username + " / " + version(v) + " " + v.name)}</option>`).join("")}</select></label></div><div class="split"><label class="field">失败 / 结束原因<input class="input" name="reason" value="${esc(filter.reason || "")}" placeholder="例如 heartbeat_timeout、execution_failed"></label><label class="field">第几次运行<input class="input" name="attempt_number" type="number" min="1" value="${esc(filter.attempt_number || "")}"></label></div><button class="button" type="submit">筛选记录</button><p class="form-error" id="runs-filter-error" hidden></p></form><div id="run-search-results">${runRowsHTML()}</div></section>
    <section class="panel stack"><h2>回放性能设置</h2><p class="small muted">只调整网页录像；机器人 RGB-D 10 Hz、动作 50 Hz 与物理规则保持固定。已有场次重试复用首次运行的设置。</p><form id="performance-form" class="stack"><div class="split"><label class="field">练习回放帧率<input class="input" name="practice_replay_fps" type="number" min="0.2" max="10" step="0.2" value="${perf.practice_replay_fps || 2}" required></label><label class="field">正式赛回放帧率<input class="input" name="official_replay_fps" type="number" min="0.2" max="10" step="0.2" value="${perf.official_replay_fps || 1}" required></label></div><label class="field">JPEG 质量<input class="input" name="jpeg_quality" type="number" min="40" max="95" value="${perf.jpeg_quality || 76}" required></label><label class="check-row"><input type="checkbox" name="spectator_view" ${perf.spectator_view !== false ? "checked" : ""}>生成裁判总览画面（关闭后仍保存选手视角和完整轨迹）</label><button class="button" type="submit" ${locked ? "disabled" : ""}>保存回放设置</button><p class="form-error" id="performance-error" hidden></p></form></section>
    <section class="panel stack"><h2>固定镜像安全检查</h2><p class="small">本次报告环境：<code>${esc(security.environment || "尚未选择")}</code>${security.stale ? " · 漏洞库已过期，请重新扫描" : ""}</p><p>${esc(security.message || "尚未运行")} · ${date(security.finished)}</p><p class="small">${security.isolation ? "容器约束检查通过；" : ""}${Object.entries(
        security.vulnerabilities || {},
    )
        .map(([k, v]) => `${esc(k)} ${v}`)
        .join(
            " · ",
        )}</p><p class="small muted">发行版已有修复包：${security.fixable_records ?? "—"} 条；暂无修复包需跟踪：${security.unfixed_records ?? "—"} 条。</p>${(security.environments || []).map((r) => `<p class="small"><code>${esc(r.environment)}</code> · ${date(r.finished)} · ${esc(r.state)} · HIGH ${r.vulnerabilities?.HIGH ?? "—"} / CRITICAL ${r.vulnerabilities?.CRITICAL ?? "—"}</p>`).join("")}<form id="security-form" class="stack"><label class="field">已发布环境<select class="input" name="environment">${(state.runtimes?.published || []).map((r) => `<option value="${r.id}" ${r.id === security.environment ? "selected" : ""}>${esc(r.id)}</option>`).join("")}</select></label><button class="button" type="submit" ${locked || security.state === "running" ? "disabled" : ""}>隔离自检并扫描漏洞</button><p class="form-error" id="security-error" hidden></p></form><details><summary>漏洞明细与可修复版本</summary><div class="table-wrap"><table class="table"><thead><tr><th>等级</th><th>编号 / 依赖</th><th>当前版本 → 修复版本</th></tr></thead><tbody>${(security.findings || []).map((f) => `<tr><td>${esc(f.Severity)}</td><td>${esc(f.VulnerabilityID)} / ${esc(f.PkgName)}</td><td>${esc(f.InstalledVersion)} → ${esc(f.FixedVersion || "当前发行版暂无修复包")}</td></tr>`).join("")}</tbody></table></div></details><p class="small muted">检查只针对所选镜像与已列出的隔离约束；发现漏洞会生成告警。更新依赖需另发环境版本。</p></section>
    <section class="panel stack"><h2>待处理告警</h2>${(o.alerts || []).map((a) => `<article class="job"><p>${esc(a.message)}</p><div class="row between"><span class="small muted">${date(a.created)}</span><button class="button ghost" type="button" data-resolve-alert="${a.id}">标记已处理</button></div></article>`).join("") || '<p class="muted">暂无待处理告警</p>'}</section></div>`
    );
}

function compareHTML() {
    const jobs = state.jobs.filter((j) => j.kind === "practice" && j.state === "completed");
    const options = (selected) =>
        jobs
            .map(
                (j, i) =>
                    `<option value="${j.id}" ${i === selected ? "selected" : ""}>${esc(j.players[0]?.name || "练习")} · ${date(j.finished)}</option>`,
            )
            .join("");
    return `<section class="panel stack section-space"><h2>比较两次练习</h2><form id="compare-form" class="stack"><div class="split"><label class="field">第一次运行<select class="input" name="first" required>${options(0)}</select></label><label class="field">第二次运行<select class="input" name="second" required>${options(1)}</select></label></div><button class="button" type="submit" ${jobs.length < 2 ? "disabled" : ""}>比较成绩与耗时</button><p class="small muted">选择相同场景与时长更便于比较。不同随机布局的单局分数可能存在波动。</p><p id="compare-error" class="form-error" role="alert" hidden></p></form><div id="compare-result"></div></section>`;
}

function lineChart(timeline, field, player, label) {
    const values = timeline.map((r) => Number(r[field + "_" + player])).filter(Number.isFinite);
    if (values.length < 2) return "";
    const max = Math.max(1, ...values);
    const points = values
        .map(
            (v, i) =>
                `${((i / (values.length - 1)) * 520).toFixed(1)},${(100 - (v / max) * 90).toFixed(1)}`,
        )
        .join(" ");
    return `<figure><figcaption class="small muted">${esc(label)} · 最大值 ${max.toFixed(1)}</figcaption><svg viewBox="0 0 520 110" role="img" aria-label="${esc(label)}随时间变化"><polyline points="${points}" stroke="#83e2d8" stroke-width="2" fill="none"/></svg></figure>`;
}

async function showDiagnostics(id) {
    const data = await api("/jobs/" + id + "/diagnostics");
    closeDialog();
    document.getElementById("dialog-title").textContent = "运行诊断";
    document.getElementById("dialog-body").innerHTML =
        `<p>${data.message ? esc(data.message) : "真实运行统计 · 响应耗时包含通信与等待"}</p>${data.players
            .map(
                (p) =>
                    `<section class="panel section-space"><h3>选手 ${p.player + 1}</h3><p>有效响应 ${p.calls} 次 · 平均 ${p.mean_ms} ms · 95% 响应不超过 ${p.p95_ms} ms · 最大 ${p.max_ms} ms</p><p class="small">${
                        Object.entries(data.event_counts?.[p.player] || {})
                            .map(([k, v]) => `${esc(eventNames[k] || k)} ${v} 次`)
                            .join(" · ") || "暂无裁判异常事件"
                    }</p>${lineChart(data.timeline, "health", p.player, "生命值")}${lineChart(data.timeline, "latency", p.player, "响应耗时 ms")}</section>`,
            )
            .join("")}`;
    dialog.showModal();
}

document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.id === "runs-filter-form")
        return formRequest(form, "runs-filter-error", async (data) => {
            state.runFilters = Object.fromEntries(Object.entries(data).filter(([, v]) => v !== ""));
            state.runFilters.page = 1;
            state.runResults = await api("/admin/runs?" + new URLSearchParams(state.runFilters));
            document.getElementById("run-search-results").innerHTML = runRowsHTML();
        });
    if (form.id === "performance-form")
        return formRequest(form, "performance-error", async (data) => {
            data.practice_replay_fps = Number(data.practice_replay_fps);
            data.official_replay_fps = Number(data.official_replay_fps);
            data.jpeg_quality = Number(data.jpeg_quality);
            data.spectator_view = form.elements.spectator_view.checked;
            await api("/admin/performance", { method: "POST", body: data });
            await sync(true);
            toast("回放设置已保存，下次新场次生效。");
        });
    if (form.id === "security-form")
        return formRequest(form, "security-error", async (data) => {
            await api("/admin/security", { method: "POST", body: data });
            await sync(true);
            toast("安全检查已启动。");
        });
    if (form.id === "tournament-form")
        return formRequest(form, "tournament-error", async (data) => {
            data.users = [...form.querySelectorAll('[name="entrant"]:checked')].map((x) => x.value);
            delete data.entrant;
            data.duration = Number(data.duration);
            data.rounds = Number(data.rounds);
            await api("/admin/tournaments", { method: "POST", body: data });
            await sync(true);
            toast("固定版本的公平赛程已生成。");
        });
    if (form.id === "runtime-form")
        return formRequest(form, "runtime-error", async (data) => {
            await api("/admin/runtimes", { method: "POST", body: data });
            await sync(true);
            toast("环境准备已开始，可在此查看结果。");
        });
    if (form.id === "compare-form")
        return formRequest(form, "compare-error", async (data) => {
            if (data.first === data.second) throw new Error("请选择两次不同的练习。");
            const rows = await api("/compare?" + new URLSearchParams(data));
            document.getElementById("compare-result").innerHTML =
                `<div class="table-wrap"><table class="table"><thead><tr><th>运行</th><th>机器人</th><th>任务分</th><th>剩余生命</th><th>实际秒数</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${r.job === data.first ? "第一次" : "第二次"}</td><td>${r.player + 1}</td><td>${r.score}</td><td>${r.health}</td><td>${r.wall_seconds}</td></tr>`).join("")}</tbody></table></div>`;
        });
});
document.addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    try {
        if (button.dataset.drill) {
            button.disabled = true;
            const result = await api("/admin/restore-drill", {
                method: "POST",
                body: { name: button.dataset.drill },
            });
            await sync(true);
            toast(`恢复演练通过，已校验 ${result.artifacts} 项产物。`);
        }
        if (button.dataset.terminate) {
            button.disabled = true;
            await api("/admin/jobs/" + button.dataset.terminate + "/terminate", { method: "POST" });
            await sync(true);
            toast("已终止场次，正在释放资源，不会自动重跑。");
        }
        if (button.dataset.runsPage) {
            state.runFilters = { ...(state.runFilters || {}), page: button.dataset.runsPage };
            state.runResults = await api("/admin/runs?" + new URLSearchParams(state.runFilters));
            document.getElementById("run-search-results").innerHTML = runRowsHTML();
        }
        if (button.dataset.tournamentPublish) {
            await api("/admin/tournaments/" + button.dataset.tournamentPublish + "/publish", {
                method: "POST",
            });
            await sync(true);
            toast("赛事总榜与回放已发布。");
        }
        if (button.dataset.attempts) {
            const id = button.dataset.attempts;
            const data = await api("/jobs/" + id + "/attempts");
            const history = await api("/jobs/" + id + "/history");
            const job = state.jobs.find((j) => j.id === id);
            const admin = state.me.role === "admin";
            closeDialog();
            document.getElementById("dialog-title").textContent = "运行记录";
            document.getElementById("dialog-body").innerHTML =
                data.attempts
                    .map(
                        (a) =>
                            `<section class="panel section-space"><h3>第 ${a.number} 次运行 · ${esc(labels[a.state] || a.state)}</h3><p>${date(a.started)} → ${a.finished ? date(a.finished) : "运行中"}</p><p>${esc(a.message)}</p><p class="small muted">原因：${esc(a.reason || "尚未结束")}</p><div class="row">${[
                                0, 1,
                            ]
                                .filter(
                                    (p) => admin || job?.players[p]?.username === state.me.username,
                                )
                                .map(
                                    (p) =>
                                        `<button class="button" type="button" data-attempt-log="${a.id}" data-job-id="${id}" data-player="${p}">选手 ${p + 1} 日志</button>`,
                                )
                                .join(
                                    "",
                                )}${admin ? `<button class="button" type="button" data-executor-log="${a.id}" data-job-id="${id}">执行日志</button>` : ""}</div>${admin ? `<details><summary>固定版本与比赛配置</summary><pre>${esc(JSON.stringify(a.snapshot, null, 2))}</pre></details>` : ""}</section>`,
                    )
                    .join("") || "<p>尚未开始执行；等待期间的取消原因保存在场次记录中。</p>";
            document
                .getElementById("dialog-body")
                .insertAdjacentHTML(
                    "beforeend",
                    `<details><summary>任务状态轨迹</summary>${history.events.map((e) => `<p class="small">${date(e.created)} · ${esc(e.from_state || "新建")} → ${esc(e.to_state)} ${esc(e.message || "")}</p>`).join("")}</details>`,
                );
            dialog.showModal();
        }
        if (button.dataset.attemptLog || button.dataset.executorLog) {
            const url = button.dataset.attemptLog
                ? `/jobs/${button.dataset.jobId}/attempts/${button.dataset.attemptLog}/logs/${button.dataset.player}`
                : `/admin/jobs/${button.dataset.jobId}/attempts/${button.dataset.executorLog}/executor-log`;
            const data = await api(url);
            const output = document.createElement("pre");
            output.textContent = data.text;
            button.closest("section").append(output);
        }
        if (button.dataset.diagnostics) await showDiagnostics(button.dataset.diagnostics);
        if (button.dataset.retry) {
            await api("/jobs/" + button.dataset.retry + "/retry", { method: "POST" });
            await sync();
            toast("原版本与布局已重新排队。");
        }
        if (button.dataset.releaseAction) {
            button.disabled = true;
            const result = await api("/admin/" + button.dataset.releaseAction, { method: "POST" });
            await sync(true);
            toast(
                result.snapshot
                    ? "备份完成：" + result.snapshot
                    : "已清理 " + result.expired_practices + " 场过期练习文件。",
            );
        }
        if (button.dataset.resolveAlert) {
            await api("/admin/alerts/" + button.dataset.resolveAlert + "/resolve", {
                method: "POST",
            });
            await sync(true);
        }
    } catch (error) {
        button.disabled = false;
        sessionError(error);
    }
});

function updateComparisonOptions() {
    const form = document.getElementById("compare-form");
    if (!form) return;
    const jobs = state.jobs.filter((j) => j.kind === "practice" && j.state === "completed");
    for (const [index, name] of ["first", "second"].entries()) {
        const select = form.elements[name];
        if (document.activeElement === select) continue;
        const ids = jobs.map((j) => j.id).join(",");
        if ([...select.options].map((o) => o.value).join(",") !== ids) {
            const previous = select.value;
            select.innerHTML = jobs
                .map(
                    (j) =>
                        `<option value="${j.id}">${esc(j.players[0]?.name || "练习")} · ${date(j.finished)}</option>`,
                )
                .join("");
            select.value = jobs.some((j) => j.id === previous)
                ? previous
                : jobs[index]?.id || jobs[0]?.id || "";
        }
    }
    form.querySelector('button[type="submit"]').disabled = jobs.length < 2;
}
