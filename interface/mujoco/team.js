"use strict";
const $ = (s) => document.querySelector(s);
const esc = (v) =>
    String(v ?? "").replace(
        /[&<>"']/g,
        (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
let me,
    jobs = [],
    replay = null,
    active = null,
    timer = null,
    refreshing = false;
const labels = {
    queued: "排队中",
    waiting_node: "等待仿真环境",
    preparing: "准备中",
    running: "比赛中",
    completed: "已完成",
    failed: "运行失败",
    cancelled: "已取消",
    mission: "委托",
    cargo: "公共交付",
    combat: "击倒贡献",
    control: "终端控制",
    city_penalty: "城市失守扣分",
    recovery: "城市恢复",
    city_saved: "成功阻止接管",
    cargo_pickup: "拾取载体",
    cargo_drop: "载体掉落",
    cargo_transfer: "队内转交",
    cargo_delivered: "载体交付",
    cargo_expired: "委托载体过期",
    damage: "机体受损",
    shield_hit: "护盾承伤",
    shield_on: "开启护盾",
    shield_off: "关闭护盾",
    death: "机体损坏",
    respawn: "机体复位",
    manual: "主动放下",
    fall_reset: "倒地复位",
    laser: "认证脉冲",
    traffic: "交通接触",
};
const label = (value) => labels[value] || value || "";
const colors = ["#39d8ff", "#ff71ad", "#ffd04d", "#7aff9d"];
function notice(message, error = false) {
    $("#notice").textContent = message;
    $("#notice").className = error ? "error" : "";
}
async function api(path, body) {
    const response = await fetch("/api" + path, {
        method: body === undefined ? "GET" : "POST",
        headers:
            body === undefined
                ? {}
                : { "Content-Type": "application/json", "X-CSRF-Token": me?.csrf || "" },
        body: body === undefined ? undefined : JSON.stringify(body),
    });
    let data;
    try {
        data = await response.json();
    } catch {
        throw Error("服务器响应格式异常");
    }
    if (response.status === 401) {
        clearInterval(timer);
        timer = null;
        replay = null;
        active = null;
        me = null;
        jobs = [];
        $("#review-panel").hidden = true;
        for (const id of [
            "#score-table",
            "#score-timeline",
            "#highlights",
            "#route-map",
            "#resource-flow",
            "#tactical-summary",
            "#team-candidates",
            "#submission-select",
            "#practice-select",
        ])
            $(id).innerHTML = "";
        $("#team-replay").removeAttribute("src");
        $("#admin-panel").hidden = true;
        $("#team-jobs").innerHTML = "";
        $("#team-board").innerHTML = "";
        $("#identity").textContent = "请重新登录";
        $("#log-panel").hidden = true;
        $("#team-log").textContent = "";
    }
    if (!response.ok)
        throw Error(
            typeof data.detail === "string" ? data.detail : "请求失败，请检查输入或重新登录",
        );
    return data;
}
const table = (headers, rows) =>
    `<table class="table"><thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((v) => `<td>${esc(v)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
async function refresh() {
    if (refreshing || !me) return;
    refreshing = true;
    try {
        const [teams, submissions, all, board, env] = await Promise.all([
            api("/teams"),
            api("/submissions"),
            api("/jobs"),
            api("/team-leaderboard"),
            api("/environment"),
        ]);
        jobs = all.filter((j) => j.rules_version === "2.4");
        const own = submissions.filter(
            (s) => s.user_id === me.id && s.api_version === 2 && s.state === "ready",
        );
        for (const id of ["#submission-select", "#practice-select"]) {
            const el = $(id),
                value = el.value;
            el.innerHTML = own
                .map((s) => `<option value="${esc(s.id)}">V${s.revision} · ${esc(s.name)}</option>`)
                .join("");
            if (own.some((s) => s.id === value)) el.value = value;
        }
        if (document.activeElement !== $("#team-form [name=name]"))
            $("#team-form [name=name]").value = teams.find((t) => t.user_id === me.id)?.name || "";
        const checked = [...document.querySelectorAll("[name=team]:checked")].map((x) => x.value);
        $("#team-candidates").innerHTML = teams
            .filter((t) => t.state === "ready" && t.api_version === 2)
            .map(
                (t) =>
                    `<label><input type="checkbox" name="team" value="${esc(t.id)}" ${checked.includes(t.id) ? "checked" : ""}> ${esc(t.name)}</label>`,
            )
            .join("");
        $("#team-jobs").innerHTML =
            jobs
                .map(
                    (j) =>
                        `<article class="job"><div class="row between"><strong>${j.kind === "official" ? "正式/调试排赛" : "四队练习"} · ${esc(j.id.slice(0, 8))}</strong><span>${esc(label(j.state))} · ${(j.progress * 100).toFixed(0)}%</span></div><p>${j.players.map((p) => esc(p.username)).join(" / ")}</p><p>${esc(j.message)} · ${j.duration}s · 出场轮换${j.spawn_rotation + 1}</p><div class="row"><button class="button" data-review="${j.id}">评分与战术回放</button><button class="button ghost" data-log="${j.id}">本队日志</button>${me.role === "admin" && j.rotation_group ? `<button class="button ghost" data-publish-group="${j.rotation_group}">整组发布</button>` : ""}</div></article>`,
                )
                .join("") || "<p>暂无四队场次。下载团队模板并通过检查后开始练习。</p>";
        $("#team-board").innerHTML = table(
            ["名次", "队伍", "累计最终分", "场次", "救城成功", "恢复贡献"],
            board.map((r) => [r.rank, r.team, r.score, r.matches, r.saved, r.contribution]),
        );
        $("#connection").textContent =
            `${env.node?.ready ? "MuJoCo策略执行环境已连接" : "执行环境等待管理员配置"} · ${env.competition_mode ? "比赛模式：练习和上传暂停" : "日常模式"} · 更新 ${new Date().toLocaleTimeString()}`;
        for (const selector of [
            "#team-form button",
            "#entry-form button",
            "#team-practice-form button",
        ])
            $(selector).disabled = !!env.competition_mode;
        $("#admin-panel").hidden = me.role !== "admin";
    } catch (error) {
        notice(error.message, true);
        $("#connection").textContent = "连接异常，将自动重试；已有比赛由服务器继续运行。";
    } finally {
        refreshing = false;
    }
}
function bindForm(selector, callback) {
    $(selector).addEventListener("submit", async (e) => {
        e.preventDefault();
        const button = e.target.querySelector("button[type=submit]");
        button.disabled = true;
        try {
            await callback(new FormData(e.target));
            await refresh();
        } catch (error) {
            notice(error.message, true);
        } finally {
            button.disabled = false;
        }
    });
}
function frame(index) {
    if (!replay?.frames.length) return;
    index = Math.max(0, Math.min(index, replay.frames.length - 1));
    $("#team-slider").value = index;
    $("#team-replay").src = `/api/jobs/${active}/frames/${index}`;
    $("#replay-time").textContent = `${replay.frames[index].time.toFixed(2)} 仿真秒`;
}
function seek(time) {
    if (!replay?.frames.length) return;
    frame(
        replay.frames.reduce(
            (best, r, i) =>
                Math.abs(r.time - time) < Math.abs(replay.frames[best].time - time) ? i : best,
            0,
        ),
    );
}
function renderTactics(tactics) {
    const routes = tactics.routes || [];
    const downsample = routes.filter(
        (_, i) => i % Math.max(1, Math.floor(routes.length / 500)) === 0,
    );
    $("#route-map").innerHTML =
        `<svg viewBox="-32 -52 64 72" role="img" aria-label="八机路线及停留热图"><path d="M-30 0H30M-30 -30H30" stroke="#3b4962" stroke-width="5"/><path d="M-16.7 0V-30M15.6 0V-30" stroke="#263249" stroke-width="3"/><text x="-30" y="3" fill="#dbeafe" font-size="1.6">霓虹大道</text><text x="-30" y="-34" fill="#dbeafe" font-size="1.6">烟火生活街</text>${Array.from(
            { length: 8 },
            (_, pid) =>
                `<polyline fill="none" stroke="${colors[Math.floor(pid / 2)]}" stroke-width=".12" ${pid % 2 ? 'stroke-dasharray=".4 .3"' : ""} points="${downsample.map((r) => `${Number(r.positions[pid][0]).toFixed(3)},${(-Number(r.positions[pid][1])).toFixed(3)}`).join(" ")}"/>${downsample
                    .filter((_, i) => i % 5 === 0)
                    .map(
                        (r) =>
                            `<circle cx="${Number(r.positions[pid][0]).toFixed(3)}" cy="${(-Number(r.positions[pid][1])).toFixed(3)}" r=".35" fill="${colors[Math.floor(pid / 2)]}" opacity=".09"/>`,
                    )
                    .join("")}`,
        ).join("")}</svg>`;
    $("#resource-flow").innerHTML = table(
        ["时间", "事件", "队伍", "物品", "目标/原因"],
        (tactics.resource_flow || [])
            .slice(-500)
            .map((e) => [
                e.time,
                label(e.type),
                e.team === undefined ? "" : e.team + 1,
                e.item,
                e.recipient === undefined ? label(e.reason) : `机器${e.recipient % 2}`,
            ]),
    );
    $("#score-timeline").innerHTML = (tactics.score_timeline || [])
        .filter((e, i, a) => e.category !== "control" || i % 20 === 0 || i === a.length - 1)
        .map(
            (e) =>
                `<button class="button ghost" data-seek="${e.time}">${e.time.toFixed(2)}s · 队${e.team === undefined ? "—" : e.team + 1} · ${esc(label(e.category || e.type))} ${e.points >= 0 ? "+" : ""}${e.points ?? ""}</button>`,
        )
        .join("");
    $("#highlights").innerHTML = (tactics.highlights || [])
        .slice(0, 40)
        .map(
            (h) =>
                `<button class="button" data-seek="${h.start}" data-clip-end="${h.end}">${esc(label(h.event.type))} ${h.event.time}s · 播放片段</button>`,
        )
        .join("");
    const summary = tactics.summary || [];
    $("#tactical-summary").innerHTML =
        table(
            [
                "队伍",
                "机器",
                "有效路程m",
                "携带秒数",
                "静止秒数",
                "掉落",
                "激光伤害",
                "交通伤害",
                "护盾吸收",
            ],
            summary.flatMap((t) =>
                t.robots.map((r) => [
                    t.team + 1,
                    r.robot,
                    r.path_meters,
                    r.carrying_seconds,
                    r.stationary_seconds,
                    r.drops,
                    r.damage_by_cause.laser || 0,
                    r.damage_by_cause.traffic || 0,
                    r.shield_absorbed,
                ]),
            ),
        ) +
        table(
            ["队伍", "委托轮次", "开始", "完成", "耗时秒"],
            summary.flatMap((t) =>
                t.missions.map((m) => [
                    t.team + 1,
                    m.round + 1,
                    m.selected_at,
                    m.completed_at ?? "未完成",
                    m.elapsed ?? "—",
                ]),
            ),
        ) +
        "<p>来自真实裁判与轨迹测量，复位瞬移不计入路程；静止时间不能直接解释为消极比赛。</p>";
}
async function review(id) {
    clearInterval(timer);
    timer = null;
    $("#play").textContent = "播放";
    const [score, tactics, frames] = await Promise.all([
        api(`/jobs/${id}/scorecard`),
        api(`/jobs/${id}/tactics`),
        api(`/jobs/${id}/replay`),
    ]);
    active = id;
    replay = frames;
    $("#review-panel").hidden = false;
    $("#score-verdict").textContent = score.verified
        ? `裁判事件核算通过 · ${score.event_count}条事件`
        : "尚未验证";
    $("#score-table").innerHTML = table(
        ["队伍", "委托", "公共交付", "击倒", "控点", "基础分", "失守扣分", "最终分"],
        score.result.teams.map((t) => [
            `队${t.team + 1} · ${t.name}`,
            t.breakdown.mission,
            t.breakdown.cargo,
            t.breakdown.combat,
            t.breakdown.control,
            t.base_score,
            t.penalty,
            t.score,
        ]),
    );
    const city = score.result.city;
    $("#city-progress").textContent =
        `城市恢复 ${city.recovery}/60 · ${city.saved ? "成功阻止无穹接管" : "城市失守，全队扣30分"}`;
    $("#recovery-progress").value = city.recovery;
    $("#team-slider").max = Math.max(0, frames.frames.length - 1);
    frame(0);
    renderTactics(tactics);
    $("#review-panel").scrollIntoView({ behavior: "smooth" });
}
document.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    try {
        if (b.dataset.review) await review(b.dataset.review);
        if (b.dataset.seek) {
            seek(Number(b.dataset.seek));
            if (b.dataset.clipEnd) play(Number(b.dataset.clipEnd));
        }
        if (b.dataset.publishGroup) {
            await api(`/admin/team-groups/${b.dataset.publishGroup}/publish`, {});
            notice("整组已发布。");
            await refresh();
        }
        if (b.dataset.log) {
            const job = jobs.find((j) => j.id === b.dataset.log);
            let found = false;
            for (let team = 0; team < 4; team++) {
                try {
                    const data = await api(`/jobs/${job.id}/logs/${team}`);
                    $("#team-log").textContent = `队${team + 1}日志：\n${data.text}`;
                    $("#log-panel").hidden = false;
                    $("#log-panel").scrollIntoView({ behavior: "smooth" });
                    found = true;
                    break;
                } catch {}
            }
            if (!found) notice("没有本队可见日志。", true);
        }
    } catch (error) {
        notice(error.message, true);
    }
});
$("#team-slider").addEventListener("input", (e) => frame(Number(e.target.value)));
function play(stopAt = Infinity) {
    if (!replay?.frames.length) return;
    clearInterval(timer);
    if (Number($("#team-slider").value) >= replay.frames.length - 1) frame(0);
    $("#play").textContent = "暂停";
    timer = setInterval(
        () => {
            let i = Number($("#team-slider").value) + 1;
            if (i > Number($("#team-slider").max)) {
                clearInterval(timer);
                timer = null;
                $("#play").textContent = "播放";
                return;
            }
            frame(i);
            if (replay.frames[i].time >= stopAt) {
                clearInterval(timer);
                timer = null;
                $("#play").textContent = "播放";
            }
        },
        1000 / Math.max(0.2, replay?.fps || 1),
    );
}
$("#play").addEventListener("click", () => {
    if (timer) {
        clearInterval(timer);
        timer = null;
        $("#play").textContent = "播放";
    } else play();
});
$("#rules-button").addEventListener("click", async () => {
    try {
        const rules = await api("/rules/2.4");
        $("#rules-text").textContent = rules.text;
        $("#rules-panel").hidden = false;
        $("#rules-panel").scrollIntoView({ behavior: "smooth" });
    } catch (error) {
        notice(error.message, true);
    }
});
$("#refresh").addEventListener("click", refresh);
bindForm("#team-form", async (f) => {
    await api("/teams", { name: f.get("name") });
    notice("队伍已保存。");
});
bindForm("#entry-form", async (f) => {
    await api("/entries", { submission_id: f.get("submission_id") });
    notice("报名版本已固定。");
});
bindForm("#team-practice-form", async (f) => {
    await api("/team-practices", {
        submission_id: f.get("submission_id"),
        duration: Number(f.get("duration")),
    });
    notice("四队八机练习已加入队列。");
});
bindForm("#team-schedule-form", async (f) => {
    const teams = f.getAll("team");
    if (teams.length !== 4) throw Error("请选择四支不同队伍");
    await api("/admin/team-matches", {
        teams,
        duration: Number(f.get("duration")),
        rotations: f.has("rotations"),
    });
    notice("赛程已固定，已进入比赛独占模式。");
});
(async () => {
    try {
        me = await api("/me");
        $("#identity").textContent =
            `${me.username} · ${me.role === "admin" ? "管理员" : "参赛队伍"}`;
        await refresh();
        setInterval(refresh, 5000);
    } catch (error) {
        notice("请先回到策略工作台登录：" + error.message, true);
    }
})();
