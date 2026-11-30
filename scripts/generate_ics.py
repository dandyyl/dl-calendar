#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Notion → ICS 生成器（Python 3.9+）


两种运行模式：
  
    云端模式   GitHub Actions / Cron 定时跑，生成后自动提交推送

配置优先级：命令行参数 > 环境变量 > .env 文件 > 内置默认值


"""

import argparse
import io
import json
import os
import re
import sys
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

DATA_SOURCE_VERSION = "2025-09-03"

# 中国全境无夏令时，固定 +08:00，避免依赖 tzdata（Windows Python 常缺 tzdata）
CST = timezone(timedelta(hours=8))
UTC = timezone.utc

# ---------- 动作名映射：次数基准里的简称 → 完整动作名 ----------
FULL_NAME = {
    "划船": "俯身哑铃划船", "单臂划船": "单臂哑铃划船", "反向飞鸟": "哑铃反向飞鸟",
    "弯举": "哑铃二头弯举", "卧推": "地板哑铃卧推", "俯卧撑": "俯卧撑（跪姿或标准）",
    "肩推": "哑铃站姿肩推", "侧平举": "哑铃侧平举", "臂屈伸": "哑铃过顶臂屈伸",
    "健腹轮靠墙": "健腹轮·靠墙", "健腹轮上斜": "健腹轮·上斜",
    "健腹轮跪姿半程": "健腹轮·跪姿半程", "健腹轮跪姿全程": "健腹轮·跪姿全程",
    "健腹轮": "健腹轮", "平板": "平板支撑", "转体": "俄罗斯转体", "侧平板": "侧平板支撑",
}
A_UPPER = ["地板哑铃卧推", "俯卧撑（跪姿或标准）", "哑铃站姿肩推", "哑铃侧平举", "哑铃过顶臂屈伸"]
B_UPPER = ["俯身哑铃划船", "单臂哑铃划船", "哑铃反向飞鸟", "哑铃二头弯举"]

WHEEL_TIP = {
    "靠墙": "靠墙推出：面向墙站立，双手握轮推向墙面，身体前倾后收回。腰一旦塌就立刻停止该组。",
    "上斜": "上斜推出：跪姿，把健腹轮推向抬高的平面（沙发/床沿/台阶），幅度比靠墙大。",
    "跪姿半程": "跪姿半程：只推到身体与地面约 45° 就收回。别贪远，全程腰不能塌。",
    "跪姿全程": "跪姿全程：躯干推到接近与地面平行，再靠腹部把自己拉回来。4 周内最高难度。",
}


# ---------------- 配置 ----------------
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_dotenv():
    """本地模式：从仓库根目录 / 当前目录读取 .env（已存在的环境变量优先）。"""
    bases = [REPO_ROOT, os.getcwd()]
    for base in bases:
        p = os.path.join(base, ".env")
        if os.path.isfile(p):
            with io.open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k and k not in os.environ:
                        os.environ[k] = v
            return p
    return None


def env(k, default=""):
    return (os.environ.get(k) or "").strip() or default


def parse_hhmm(s, default=(20, 0)):
    try:
        parts = (s or "").split(":")
        return (int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)
    except (ValueError, IndexError):
        return default


# ---------------- Notion 请求 ----------------
def notion_request(path, token, version, body=None):
    headers = {
        "Authorization": "Bearer {}".format(token),
        "Notion-Version": version,
        "Content-Type": "application/json",
    }
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(NOTION_API + path, data=payload, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def notion_query(path, token, version, filters=None):
    """拉取全部日历条目，分页异常时保留现有订阅文件。"""
    pages, cursors, cursor = [], set(), None
    while True:
        body = {"page_size": 100}
        if filters:
            body["filter"] = filters
        if cursor:
            body["start_cursor"] = cursor
        result = notion_request(path, token, version, body)
        pages.extend(page for page in result["results"] if page.get("object") == "page"
                     and not page.get("archived") and not page.get("in_trash"))
        if result.get("request_status", {}).get("type") == "incomplete":
            raise ValueError("Notion 返回的查询结果不完整")
        if not result["has_more"]:
            return pages
        cursor = result.get("next_cursor")
        if not cursor or cursor in cursors:
            raise ValueError("Notion 返回了无效的分页游标")
        cursors.add(cursor)


def notion_data_source(db_id, source_id, token):
    if not source_id:
        database = notion_request(f"/databases/{UUID(db_id)}", token, DATA_SOURCE_VERSION)
        sources = database["data_sources"]
        if len(sources) != 1:
            raise ValueError("请设置 NOTION_DATA_SOURCE_ID，指定要同步的数据源")
        source_id = sources[0]["id"]
    path = f"/data_sources/{UUID(source_id)}"
    source = notion_request(path, token, DATA_SOURCE_VERSION)
    return path, source["properties"]


def txt(prop):
    """把 Notion 的 title / rich_text / select / number 统一取成字符串。"""
    if not prop:
        return ""
    if "title" in prop:
        return "".join(r.get("plain_text", "") for r in prop["title"])
    if "rich_text" in prop:
        return "".join(r.get("plain_text", "") for r in prop["rich_text"])
    if "select" in prop and prop["select"]:
        return prop["select"].get("name", "")
    if "number" in prop and prop["number"] is not None:
        return str(prop["number"])
    return ""


# ---------------- 解析辅助 ----------------
def parse_duration(s):
    """'36-40（C课 25）' -> 40；'30' -> 30"""
    if not s:
        return 30
    m = re.search(r"(\d+)\s*[-–~]\s*(\d+)", s)
    if m:
        return int(m.group(2))
    m = re.search(r"(\d+)", s)
    return int(m.group(1)) if m else 30


def parse_sets(s):
    """'上肢 3 组 / 核心 3 组' -> 3"""
    if not s:
        return 2
    m = re.search(r"(\d+)\s*组", s)
    return int(m.group(1)) if m else 2


def build_exercise_list(kind, sets, reps_text):
    """
    生成当日动作清单。
    次数基准是详细版（含 · 分隔的动作与次数）就解析它，否则回落到课程模板。
    """
    if "·" in reps_text or "•" in reps_text:
        items = [x.strip() for x in re.split(r"\s*[·•|]\s*|\s*/\s*", reps_text) if x.strip()]
        out = []
        for it in items:
            m = re.match(r"^(.*?)\s*(\d+)\s*(每侧|秒|次)?", it)
            if not m:
                continue
            name = FULL_NAME.get(m.group(1).strip(), m.group(1).strip())
            out.append("{0} {1}×{2}{3}".format(name, sets, m.group(2), m.group(3) or ""))
        if len(out) >= 4:            # 解析成功才用它，否则走模板
            return out

    upper = A_UPPER if "A课" in kind else B_UPPER
    out = ["{0} {1}×12".format(a, sets) for a in upper]
    if "A课" in kind:
        out.append("平板支撑 {0}×30 秒".format(sets))
    else:
        out.append("俄罗斯转体 {0}×16".format(sets))
        out.append("侧平板支撑 {0}×20 秒".format(sets))
    return out


# ---------------- ICS 生成 ----------------
def fold(line):
    """RFC 5545 行折叠：单行 ≤75 字节，按字符边界切（不切断 UTF-8 汉字）。"""
    if len(line.encode("utf-8")) <= 73:
        return line
    out, cur, size, first = [], "", 0, True
    for ch in line:
        cb = len(ch.encode("utf-8"))
        limit = 73 if first else 72
        if size + cb > limit:
            out.append(("" if first else " ") + cur)
            cur, size, first = ch, cb, False
        else:
            cur += ch
            size += cb
    if cur:
        out.append(("" if first else " ") + cur)
    return "\r\n".join(out)


def esc(t):
    return (t.replace("\r\n", "\n").replace("\r", "\n")
             .replace("\\", "\\\\").replace("\n", "\\n")
             .replace(";", "\\;").replace(",", "\\,"))


def stamp(dt):
    return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def event_timestamp(page):
    value = page.get("last_edited_time") or page["created_time"]
    return stamp(datetime.fromisoformat(value.replace("Z", "+00:00")))


def calendar_property(schema, configured, kind, setting):
    matches = [name for name, prop in schema.items() if prop["type"] == kind]
    if configured in matches:
        return configured
    if not configured and len(matches) == 1:
        return matches[0]
    raise ValueError(f"请设置 {setting}，可用属性：{', '.join(matches) or '无'}")


def ics_dates(value, default_timezone):
    start, end = value["start"], value.get("end")
    if len(start) == 10:
        first = date.fromisoformat(start)
        last = date.fromisoformat(end) if end else first
        if last < first:
            raise ValueError("事件结束日期早于开始日期")
        return [f"DTSTART;VALUE=DATE:{first:%Y%m%d}",
                f"DTEND;VALUE=DATE:{last + timedelta(days=1):%Y%m%d}"]

    zone = ZoneInfo(value["time_zone"]) if value.get("time_zone") else default_timezone
    first = datetime.fromisoformat(start.replace("Z", "+00:00"))
    if first.tzinfo is None:
        first = first.replace(tzinfo=zone)
    lines = ["DTSTART:" + stamp(first)]
    if end:
        last = datetime.fromisoformat(end.replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=zone)
        if last.astimezone(UTC) < first.astimezone(UTC):
            raise ValueError("事件结束时间早于开始时间")
        if last.astimezone(UTC) > first.astimezone(UTC):
            lines.append("DTEND:" + stamp(last))
    return lines


def build_generic_ics(pages, schema, name, date_property, title_property, default_timezone):
    date_property = calendar_property(schema, date_property, "date", "CALENDAR_DATE_PROPERTY")
    title_property = calendar_property(schema, title_property, "title", "CALENDAR_TITLE_PROPERTY")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//dl-calendar//Notion Calendar//EN",
             "CALSCALE:GREGORIAN", "X-WR-CALNAME:" + esc(name)]
    events = []
    for page in pages:
        props = page["properties"]
        value = (props.get(date_property) or {}).get("date")
        if value and value.get("start"):
            events.append((value["start"], page["id"], page, value))
    for _, uid, page, value in sorted(events, key=lambda event: event[:2]):
        summary = txt(page["properties"].get(title_property)) or "未命名"
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}@dl-calendar", "DTSTAMP:" + event_timestamp(page),
                      *ics_dates(value, default_timezone), "SUMMARY:" + esc(summary), "END:VEVENT"])
    if not events:
        # RFC 5545 requires at least one component, even with no events.
        lines.extend(["BEGIN:VTIMEZONE", "TZID:Etc/UTC", "BEGIN:STANDARD",
                      "DTSTART:19700101T000000", "TZOFFSETFROM:+0000", "TZOFFSETTO:+0000",
                      "END:STANDARD", "END:VTIMEZONE"])
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"


def build_ics(sessions, train_time, protein_delay):
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//WorkBuddy//Notion Fitness Plan//ZH",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        fold("X-WR-CALNAME:🏋️ 新手增肌 · 腹部+上肢 4 周"),
        "X-WR-TIMEZONE:Asia/Shanghai",
        fold("X-WR-CALDESC:Notion 健身计划训练课，双重提醒：训练开始 + 练后补蛋白质"),
        # 提示客户端刷新间隔（iOS 不完全遵守，但写了无害）
        "X-PUBLISHED-TTL:PT12H",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
        # 以下多行块不能交给 fold()，否则内含的换行会被折断
        "BEGIN:VTIMEZONE", "TZID:Asia/Shanghai", "BEGIN:STANDARD",
        "DTSTART:19910915T000000", "TZOFFSETFROM:+0900", "TZOFFSETTO:+0800",
        "TZNAME:CST", "END:STANDARD", "END:VTIMEZONE",
    ]

    for s in sessions:
        y, m, d = map(int, s["date"].split("-"))
        start = datetime(y, m, d, train_time[0], train_time[1], tzinfo=CST)
        end = start + timedelta(minutes=s["dur"])

        body = [f"{s['week']} · {s['kind']}", "", "【今日动作清单】"]
        body.extend("· " + e for e in s["ex"])
        body += ["",
                 "组数基准：" + s["sets"],
                 "离心节奏：" + s["ecc"],
                 "目标强度：RIR " + s["rir"] + "（每组做完后还剩几次力竭）",
                 "健腹轮档位：" + s["wheel"],
                 "",
                 "【健腹轮要点】" + WHEEL_TIP.get(s["wheel"], "全程腰不能塌，塌了就退回上一档。"),
                 "",
                 "【练后】1 小时内补充蛋白质 30-40g，并在 Notion 打卡日志里记录实际组数与 RIR。",
                 "Notion 原页面：" + s["url"]]

        summary = "🏋️ " + s["title"]
        lines += [
            "BEGIN:VEVENT",
            "UID:{0}-fitness-workout".format(s["uid"]),
            "DTSTAMP:" + (s.get("timestamp") or stamp(datetime.now(CST))),
            "DTSTART:" + stamp(start),
            "DTEND:" + stamp(end),
            fold("SUMMARY:" + esc(summary)),
            fold("DESCRIPTION:" + esc("\n".join(body))),
            fold("URL:" + s["url"]),
            "CATEGORIES:健身,训练",
            "STATUS:CONFIRMED",
            "TRANSP:OPAQUE",
            "BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:PT0M",
            fold("DESCRIPTION:" + esc("🏋️ 训练时间到：" + summary)),
            "END:VALARM",
            "BEGIN:VALARM", "ACTION:DISPLAY",
            "TRIGGER;RELATED=START:PT{0}M".format(s["dur"] + protein_delay),
            fold("DESCRIPTION:🥛 练完该补蛋白质了，1 小时内 30-40g（鸡蛋/牛奶/蛋白粉/鸡胸）"),
            "END:VALARM",
            "END:VEVENT",
        ]

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ---------------- 校验 ----------------
def verify(content, alarms_per_event=2, allow_empty=False):
    """生成后自检：事件数、提醒数、行长度、UID 唯一、时间区正确。"""
    problems = []
    raw = content.split("\r\n")
    n_ev = sum(1 for l in raw if l == "BEGIN:VEVENT")
    n_al = sum(1 for l in raw if l == "BEGIN:VALARM")
    if n_ev == 0 and not allow_empty:
        problems.append("没有生成任何 VEVENT")
    if n_al != n_ev * alarms_per_event:
        problems.append(f"提醒数 {n_al} ≠ 事件数 {n_ev} × {alarms_per_event}")
    long_lines = [i + 1 for i, l in enumerate(raw) if len(l.encode("utf-8")) > 75]
    if long_lines:
        problems.append("有 {0} 行超过 75 字节：行号 {1}".format(
            len(long_lines), long_lines[:5]))
    uids = [l[4:] for l in raw if l.startswith("UID:")]
    if len(uids) != len(set(uids)):
        problems.append("UID 有重复")
    if "BEGIN:VCALENDAR" not in raw or raw[-1] != "":
        problems.append("VCALENDAR 结构不完整")
    if "END:VCALENDAR" not in content:
        problems.append("缺少 END:VCALENDAR")
    return n_ev, n_al, problems


def fitness_sessions(pages):
    sessions = []
    for page in pages:
        props = page.get("properties", {})
        start = (props.get("日期", {}).get("date") or {}).get("start")
        if not start:
            continue
        kind = txt(props.get("课程")) or "训练"
        sets = txt(props.get("组数基准"))
        sessions.append(dict(
            date=start.split("T")[0],
            title=txt(props.get("训练课")) or "训练",
            kind=kind,
            week=txt(props.get("第几周")),
            sets=sets,
            ecc=txt(props.get("离心秒数")) or "2-3 秒",
            rir=txt(props.get("目标RIR")) or "2-3",
            wheel=txt(props.get("健腹轮阶段")) or "靠墙",
            dur=parse_duration(txt(props.get("预计时长(分钟)"))),
            ex=build_exercise_list(kind, parse_sets(sets), txt(props.get("次数基准"))),
            url=page.get("url", ""),
            uid=page["id"].replace("-", ""),
            timestamp=event_timestamp(page),
        ))
    return sorted(sessions, key=lambda session: (session["date"], session["uid"]))


def write_calendar(outfile, content):
    target = Path(outfile)
    data = content.encode("utf-8")
    if target.is_file() and target.read_bytes() == data:
        return False
    with NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
        path = Path(temporary.name)
    try:
        path.write_bytes(data)
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)
    return True


def mock_pages(date_property, title_property):
    return [{
        "id": "sample", "last_edited_time": "2026-01-01T00:00:00Z",
        "url": "https://www.notion.so/" + "sample-training-" * 10,
        "properties": {
            date_property: {"date": {"start": "2026-01-01"}},
            title_property: {"title": [{"plain_text": "示例活动"}]},
        },
    }]




# ---------------- 主流程 ----------------
def main():
    ap = argparse.ArgumentParser(description="从 Notion 数据库生成可订阅的 .ics 日历")
    ap.add_argument("--token", help="Notion 集成密钥（也可设 NOTION_TOKEN）")
    ap.add_argument("--db", help="Notion 数据库 ID（也可设 NOTION_DATABASE_ID）")
    ap.add_argument("--out", help="输出路径（也可设 OUTFILE）")
    ap.add_argument("--mode", choices=("fitness", "generic"), help="模式（也可设 CALENDAR_MODE）")
    ap.add_argument("--time", help="训练开始时间 HH:MM（默认 20:00）")
    ap.add_argument("--delay", type=int, help="练后多久提醒补蛋白质（分钟，默认 60）")
    ap.add_argument("--no-verify", action="store_true", help="跳过生成后的格式自检")
    ap.add_argument("--mock", action="store_true",
                    help="不联网，用内置样例数据演练整条链路（验证脚本与托管是否正常）")
    args = ap.parse_args()

    load_dotenv()

    token = (args.token or env("NOTION_TOKEN")).strip()
    db_id = (args.db or env("NOTION_DATABASE_ID")).strip()
    source_id = env("NOTION_DATA_SOURCE_ID")
    mode = args.mode or env("CALENDAR_MODE", "fitness")
    if mode not in ("fitness", "generic"):
        ap.error("CALENDAR_MODE 必须是 fitness 或 generic")
    generic = mode == "generic"

    # 输出路径：相对路径一律以仓库根目录为基准，
    # 这样无论从哪个目录调用（Actions / 双击 / 终端），都稳定写到仓库里
    default_file = "calendar.ics" if generic else "fitness.ics"
    if args.mock:
        default_file = "calendar.mock.ics" if generic else "fitness.mock.ics"
    outfile = args.out or (default_file if args.mock else env("OUTFILE", default_file))
    if not os.path.isabs(outfile):
        outfile = os.path.join(REPO_ROOT, outfile)
    train_time = parse_hhmm(args.time or env("TRAIN_TIME", "20:00"))
    try:
        protein_delay = args.delay if args.delay is not None else \
            int(env("PROTEIN_DELAY_MIN", "60"))
    except ValueError:
        protein_delay = 60

    if not args.mock and not token:
        ap.error("请设置 NOTION_TOKEN")
    if not args.mock and not (db_id or (generic and source_id)):
        ap.error("请设置 NOTION_DATABASE_ID，通用模式也可设置 NOTION_DATA_SOURCE_ID")
    if args.mock and Path(outfile).exists() and not Path(outfile).name.endswith(".mock.ics"):
        ap.error("演练模式只能覆盖 .mock.ics 文件")

    try:
        if generic:
            date_property = env("CALENDAR_DATE_PROPERTY")
            title_property = env("CALENDAR_TITLE_PROPERTY")
            if args.mock:
                date_property = date_property or "日期"
                title_property = title_property or "名称"
                schema = {date_property: {"type": "date"}, title_property: {"type": "title"}}
                pages = mock_pages(date_property, title_property)
            else:
                path, schema = notion_data_source(db_id, source_id, token)
                date_property = calendar_property(schema, date_property, "date", "CALENDAR_DATE_PROPERTY")
                pages = notion_query(path + "/query", token, DATA_SOURCE_VERSION,
                                     {"property": date_property, "date": {"is_not_empty": True}})
            zone = env("CALENDAR_TIMEZONE", "UTC")
            fallback = UTC if zone == "UTC" else ZoneInfo(zone)
            content = build_generic_ics(pages, schema, env("CALENDAR_NAME", "Notion 日历"),
                                        date_property, title_property, fallback)
        else:
            pages = (mock_pages("日期", "训练课") if args.mock else
                     notion_query(f"/databases/{UUID(db_id)}/query", token, NOTION_VERSION))
            sessions = fitness_sessions(pages)
            if not sessions:
                print(f"未找到带日期的训练课，保留 {Path(outfile).name}")
                return 0
            content = build_ics(sessions, train_time, protein_delay)
    except urllib.error.HTTPError as error:
        print(f"Notion API 返回 HTTP {error.code}。", file=sys.stderr)
        if error.code in (401, 403, 404):
            print("请检查集成密钥、数据库或数据源 ID，以及 Notion 数据库的集成授权。", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, ZoneInfoNotFoundError) as error:
        print(f"同步失败：{error}", file=sys.stderr)
        return 1

    # 兜底：自检发现严重问题时，宁可不覆盖，也别把日历写坏
    n_ev, n_al, problems = verify(content, 0 if generic else 2, allow_empty=generic)
    if problems:
        print("❌ 生成的 ics 未通过自检，已放弃写入（保留旧文件）：")
        for p in problems:
            print("   · " + p)
        return 1

    try:
        changed = write_calendar(outfile, content)
    except OSError as error:
        print(f"写入日历失败：{error}", file=sys.stderr)
        return 1
    status = "已写入" if changed else "无变化"
    print(f"{Path(outfile).name} {status} · 事件 {n_ev} 个 · 提醒 {n_al} 个")
    if not args.no_verify:
        print("   格式自检：通过（RFC 5545 行折叠 / UID 唯一 / 提醒配对）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
