from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont


@lru_cache(maxsize=1)
def display_fonts():
    try:
        return ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 18), ImageFont.truetype(
            "C:/Windows/Fonts/msyh.ttc", 14
        )
    except OSError:
        return ImageFont.load_default(), ImageFont.load_default()


def composite(arena, spectator=True):
    if arena.config.rules_version == "2.4":
        return team_composite(arena, spectator)
    canvas = Image.new("RGB", (960, 760), "#101824")
    draw = ImageDraw.Draw(canvas)
    font, small = display_fonts()
    city = arena.config.scene == "cyber_city"
    draw.text(
        (22, 12),
        "NEON DISTRICT · G1 赛博街区" if city else "G1 视觉寻物与对抗 · 本地原型",
        font=font,
        fill="#e2ebf5",
    )
    draw.text(
        (670, 14),
        f"仿真时间 {arena.time:.1f} / {arena.config.duration:.0f} 秒",
        font=small,
        fill="#90a5ba",
    )
    for pid, p in enumerate(arena.referee.players):
        text = f"选手 {pid + 1}   任务分 {p.score:g}   生命 {p.health:g}"
        if p.respawn_at is not None:
            text += "   重生中"
        elif p.disabled_until > arena.time:
            text += "   暂时禁火"
        draw.text((22 + pid * 470, 49), text, font=font, fill="#7dd3fc" if pid == 0 else "#f9a8d4")
    if spectator:
        canvas.paste(
            Image.fromarray(arena.overview(camera="city_hero" if city else "overview")).resize(
                (720, 480)
            ),
            (0, 90),
        )
    else:
        draw.text(
            (22, 270), "裁判总览已关闭以减少渲染开销；完整轨迹仍保存", font=font, fill="#90a5ba"
        )
    for pid in (0, 1):
        visual = arena._camera_frame(pid) if arena.cameras else None
        x, y = 722, 110 + pid * 225
        draw.text((x + 8, y - 20), f"选手 {pid + 1} · RGB 摄像头", font=small, fill="#cbd5e1")
        if visual:
            image = Image.fromarray(visual["rgb"]).resize((232, 174))
            canvas.paste(image, (x, y + 6))
    if city:
        from .city import VENUES, hiding_spots

        scene_text = f"双主街 / {len(VENUES)} 个可进入区域 / {len(hiding_spots())} 个候选藏点"
    else:
        scene_text = "任务：公共红杯 / 选手 1 蓝杯 / 选手 2 绿杯"
    draw.text((22, 585), scene_text, font=font, fill="#e2ebf5")
    draw.text(
        (22, 617),
        f"车辆撞击扣 {arena.config.traffic_damage:g} 生命；同车 {arena.config.traffic_contact_cooldown:g} 秒冷却。目标分布在室内，需自主搜索。"
        if city
        else "打错扣自身生命；对手被命中后扣血并暂时禁火；倒地 10 秒未起身则复位。",
        font=small,
        fill="#90a5ba",
    )
    events = [e for e in arena.referee.events if e["type"] not in ("invalid_action",)][-3:]
    for index, event in enumerate(events):
        detail = f"{event['time']:.2f}s  {event['type']}  player={event.get('player', '-')}"
        if "target" in event:
            detail += f"  {event['target']}  +{event['points']:g}"
        draw.text((22, 648 + index * 27), detail, font=small, fill="#a7bacd")
    return canvas


def team_composite(arena, spectator=True):
    canvas = Image.new("RGB", (1280, 960), "#101824")
    draw = ImageDraw.Draw(canvas)
    font, small = display_fonts()
    result = arena.referee.result()
    draw.text(
        (20, 10),
        f"NEON ARENA 2.4 · 无穹危机 · {arena.time:.1f}/{arena.config.duration:g}s",
        font=font,
        fill="white",
    )
    draw.text(
        (20, 42),
        f"城市恢复 {result['city']['recovery']}/60 · {'阻止接管' if result['city']['saved'] else '未达标将全队扣30分'}",
        font=font,
        fill="#83e2d8",
    )
    for i, t in enumerate(result["teams"]):
        draw.text(
            (20 + i * 310, 78),
            f"{t['name']} 分数 {t['score']:g} · 贡献 {t['recovery_contribution']:g}",
            font=small,
            fill="white",
        )
    if spectator:
        canvas.paste(Image.fromarray(arena.overview(960, 480, "aerial")), (160, 112))
    for pid in range(8):
        x = (pid % 4) * 320
        y = 610 + (pid // 4) * 175
        p = arena.referee.players[pid]
        draw.text(
            (x + 8, y),
            f"队{pid // 2 + 1} 机{pid % 2} HP {p.health:g} 盾 {p.shield:.0f}",
            font=small,
            fill="#b6cadd",
        )
        if arena.cameras:
            canvas.paste(
                Image.fromarray(arena._camera_frame(pid)["rgb"]).resize((240, 144)), (x + 8, y + 26)
            )
    return canvas


def save_gif(frames, path, seconds_per_frame=1):
    if frames:
        frames[0].save(
            path,
            save_all=True,
            append_images=frames[1:],
            duration=round(1000 * seconds_per_frame),
            loop=0,
        )
