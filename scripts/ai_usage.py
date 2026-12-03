#!/usr/bin/env python3
"""Draw a GitHub-style wall of my AI coding usage, one row per provider.

Reads `ccusage daily --json` on this Mac and on the K8 (over ssh), merges the
two, and writes assets/ai-usage.svg and assets/ai-usage-dark.svg (README),
plus assets/ai-usage-full.svg (dark, full-tab viewer with instant tooltips and
an extra row with my GitHub contributions).

  python3 scripts/ai_usage.py                 # since 2026-06-01, Mac + K8
  python3 scripts/ai_usage.py --no-k8         # Mac only
  python3 scripts/ai_usage.py --since 20260901

Costs are API-equivalent prices computed by ccusage, not what I actually pay.
"""
import argparse
import datetime as dt
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TZ = "Europe/Paris"

PROVIDERS = [
    # key, label, tool, light palette (level 1..4), dark palette (level 1..4)
    ("anthropic", "Anthropic", "Claude Code",
     ["#f6d5c8", "#eba98f", "#de7c58", "#b4532f"],
     ["#4a2a1f", "#7c3f28", "#c0603b", "#f08a62"]),
    ("openai", "OpenAI", "Codex",
     ["#d0d7de", "#afb8c1", "#6e7781", "#24292f"],
     ["#30363d", "#6e7681", "#b1bac4", "#f0f6fc"]),
    ("google", "Google", "Antigravity",
     ["#cfe0fc", "#97bcf7", "#5590ee", "#2a5fc4"],
     ["#172c52", "#204384", "#3369d1", "#6d9cf5"]),
]

# GitHub contributions row, in GitHub's usual greens (OpenAI uses greys/white)
GITHUB_ROW = ("github", "GitHub", "Contributions",
              ["#9be9a8", "#40c463", "#30a14e", "#216e39"],
              ["#0e4429", "#006d32", "#26a641", "#39d353"])

THEMES = {
    "light": dict(bg="none", text="#1f2328", muted="#59636e", empty="#ebedf0", border="#d1d9e0"),
    "dark": dict(bg="none", text="#f0f6fc", muted="#9198a1", empty="#151b23", border="#3d444d"),
    # full-tab viewer opened from the README: dark page, instant tooltips
    "full": dict(bg="#0d1117", text="#f0f6fc", muted="#9198a1", empty="#151b23", border="#3d444d"),
}


def provider_of(model: str) -> str | None:
    m = model.lower()
    if re.search(r"claude|opus|sonnet|haiku|fable", m):
        return "anthropic"
    if re.search(r"gpt|codex|^o\d", m):
        return "openai"
    if "gemini" in m:
        return "google"
    return None


def ccusage(since: str, remote: str | None) -> list[dict]:
    cmd = f"ccusage daily --json --since {since} -z {TZ} 2>/dev/null"
    argv = ["ssh", remote, f"bash -lc '{cmd}'"] if remote else ["bash", "-lc", cmd]
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout
    return json.loads(out)["daily"]


def collect(since: str, hosts: list[str | None]):
    days: dict[dt.date, dict[str, dict]] = {}
    for host in hosts:
        for row in ccusage(since, host):
            day = dt.date.fromisoformat(row["period"])
            for b in row["modelBreakdowns"]:
                p = provider_of(b["modelName"])
                if p is None:
                    continue
                tokens = (b["inputTokens"] + b["outputTokens"]
                          + b["cacheCreationTokens"] + b["cacheReadTokens"])
                cell = days.setdefault(day, {}).setdefault(p, {"tokens": 0, "cost": 0.0})
                cell["tokens"] += tokens
                cell["cost"] += b["cost"]
    return days


def github_contributions(start: dt.date, end: dt.date) -> dict[dt.date, int]:
    """Daily contribution counts from my GitHub calendar (needs the gh CLI)."""
    query = ("query($from:DateTime!,$to:DateTime!){viewer{contributionsCollection(from:$from,to:$to)"
             "{contributionCalendar{weeks{contributionDays{date contributionCount}}}}}}")
    try:
        out = subprocess.run(
            ["gh", "api", "graphql", "-f", f"query={query}",
             "-F", f"from={start.isoformat()}T00:00:00Z", "-F", f"to={end.isoformat()}T23:59:59Z"],
            capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return {}
    weeks = json.loads(out)["data"]["viewer"]["contributionsCollection"]["contributionCalendar"]["weeks"]
    return {dt.date.fromisoformat(d["date"]): d["contributionCount"]
            for w in weeks for d in w["contributionDays"]}


def human_tokens(n: float) -> str:
    for unit, div in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if n >= div:
            v = n / div
            return f"{v:.1f}{unit}" if v < 100 else f"{v:.0f}{unit}"
    return str(int(n))


def human_cost(c: float) -> str:
    return f"${c:,.0f}"


def levels(values: list[int]) -> list[int]:
    """GitHub-style quartile thresholds over the non-zero provider-days."""
    nz = sorted(v for v in values if v > 0)
    if not nz:
        return [1, 1, 1]
    q = lambda f: nz[min(len(nz) - 1, int(f * len(nz)))]
    return [q(0.25), q(0.5), q(0.75)]


def level_of(v: int, th: list[int]) -> int:
    if v <= 0:
        return 0
    return 1 + sum(v > t for t in th)


def render(days, start: dt.date, end: dt.date, theme: str, commits: dict | None = None) -> str:
    t = THEMES[theme]
    full = theme == "full"
    tips = []  # (x, y, provider label, tokens, cost, date) for the full viewer
    cell, gap = 10, 3
    pitch = cell + gap
    first = start - dt.timedelta(days=start.weekday())  # Monday of the first week
    weeks = (end - first).days // 7 + 1

    label_w = 190
    pad = 16
    grid_x = pad + label_w
    head_h = 76
    block_h = 7 * pitch - gap
    block_gap = 22
    width = grid_x + weeks * pitch - gap + pad
    shown = [p for p in PROVIDERS if any(p[0] in d for d in days.values())]
    commits = {d: n for d, n in (commits or {}).items() if start <= d <= end}
    rows = len(shown) + (1 if commits else 0)
    height = head_h + rows * (block_h + block_gap) - block_gap + 58

    grand_tokens = sum(c["tokens"] for d in days.values() for c in d.values())
    grand_cost = sum(c["cost"] for d in days.values() for c in d.values())

    font = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
    if full:
        # Fills the browser tab, centered, on a dark page. Tooltips are pure CSS:
        # raw.githubusercontent.com blocks scripts but allows inline styles.
        m = 24
        s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%" '
             f'viewBox="{-m} {-m} {width + 2 * m} {height + 2 * m}" preserveAspectRatio="xMidYMid meet" '
             f'font-family="{font}">',
             f'<style>:root{{background:{t["bg"]}}}'
             '.day .ring,.day .bubble{visibility:hidden;pointer-events:none}'
             '.day:hover .ring,.day:hover .bubble{visibility:visible}'
             + "".join(f'.day:has(.r{r}:hover) .bubble{{transform:translateY({r * (block_h + block_gap)}px)}}'
                       for r in range(1, rows))
             + '</style>']
    else:
        s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
             f'viewBox="0 0 {width} {height}" font-family="{font}">']
    s.append(f'<text x="{pad}" y="24" font-size="15" font-weight="600" fill="{t["text"]}">'
             f'Larp Meter</text>')
    s.append(f'<text x="{pad}" y="43" font-size="11.5" fill="{t["muted"]}">'
             f'{human_tokens(grand_tokens)} tokens · {human_cost(grand_cost)} API-equivalent · '
             f'{start.strftime("%b %-d, %Y")} → {end.strftime("%b %-d, %Y")}</text>')

    # month labels
    seen = set()
    for w in range(weeks):
        d = first + dt.timedelta(weeks=w)
        for k in range(7):
            dd = d + dt.timedelta(days=k)
            if dd.day == 1 and start <= dd <= end and (dd.year, dd.month) not in seen:
                seen.add((dd.year, dd.month))
                s.append(f'<text x="{grid_x + w * pitch}" y="{head_h - 6}" font-size="10" '
                         f'fill="{t["muted"]}">{dd.strftime("%b")}</text>')
                break

    # one scale shared by all providers, so colours compare across rows
    th = levels([c["tokens"] for d in days.values() for c in d.values()])

    y0 = head_h
    for row, (key, label, tool, light, dark) in enumerate(shown):
        pal = light if theme == "light" else dark
        tool_name = tool
        vals = {d: v[key]["tokens"] for d, v in days.items() if key in v}
        tok = sum(vals.values())
        cost = sum(v[key]["cost"] for v in days.values() if key in v)
        active = sum(1 for v in vals.values() if v > 0)

        s.append(f'<circle cx="{pad + 5}" cy="{y0 + 10}" r="5" fill="{pal[2]}"/>')
        s.append(f'<text x="{pad + 16}" y="{y0 + 14}" font-size="13" font-weight="600" '
                 f'fill="{t["text"]}">{label}<tspan font-weight="400" fill="{t["muted"]}"> · {tool}</tspan></text>')
        s.append(f'<text x="{pad + 16}" y="{y0 + 36}" font-size="12" fill="{t["text"]}">'
                 f'{human_tokens(tok)} tokens</text>')
        s.append(f'<text x="{pad + 16}" y="{y0 + 54}" font-size="12" fill="{t["text"]}">'
                 f'{human_cost(cost)}</text>')
        s.append(f'<text x="{pad + 16}" y="{y0 + 72}" font-size="11" fill="{t["muted"]}">'
                 f'{active} active days</text>')

        for w in range(weeks):
            for k in range(7):
                d = first + dt.timedelta(weeks=w, days=k)
                if d < start or d > end:
                    continue
                v = vals.get(d, 0)
                lv = level_of(v, th)
                fill = t["empty"] if lv == 0 else pal[lv - 1]
                x, y = grid_x + w * pitch, y0 + k * pitch
                day_cost = days.get(d, {}).get(key, {}).get("cost", 0)
                if full:
                    s.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2" fill="{fill}"/>')
                    tips.append((row, x, y, tool_name, pal[2], v, day_cost, d))
                else:
                    tip = f'{d.isoformat()}: {human_tokens(v)} tokens, {human_cost(day_cost)}'
                    s.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2" '
                             f'fill="{fill}"><title>{tip}</title></rect>')
        y0 += block_h + block_gap

    if commits:
        key, label, tool, light, dark = GITHUB_ROW
        pal = light if theme == "light" else dark
        cth = levels(list(commits.values()))
        total = sum(commits.values())
        active = sum(1 for n in commits.values() if n > 0)
        s.append(f'<circle cx="{pad + 5}" cy="{y0 + 10}" r="5" fill="{pal[2]}"/>')
        s.append(f'<text x="{pad + 16}" y="{y0 + 14}" font-size="13" font-weight="600" '
                 f'fill="{t["text"]}">{label}<tspan font-weight="400" fill="{t["muted"]}"> · {tool}</tspan></text>')
        s.append(f'<text x="{pad + 16}" y="{y0 + 36}" font-size="12" fill="{t["text"]}">'
                 f'{total:,} contributions</text>')
        s.append(f'<text x="{pad + 16}" y="{y0 + 54}" font-size="11" fill="{t["muted"]}">'
                 f'{active} active days</text>')
        for w in range(weeks):
            for k in range(7):
                d = first + dt.timedelta(weeks=w, days=k)
                if d < start or d > end:
                    continue
                n = commits.get(d, 0)
                lv = level_of(n, cth)
                fill = t["empty"] if lv == 0 else pal[lv - 1]
                x, y = grid_x + w * pitch, y0 + k * pitch
                if full:
                    s.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2" fill="{fill}"/>')
                    tips.append((len(shown), x, y, "GitHub", pal[2], n, None, d))
                else:
                    word = "contribution" if n == 1 else "contributions"
                    s.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2" '
                             f'fill="{fill}"><title>{d.isoformat()}: {n} {word}</title></rect>')
        y0 += block_h + block_gap

    # legend (colour scale on its own line, footnote underneath)
    ly = height - 36
    s.append(f'<text x="{pad}" y="{ly + 29}" font-size="10" fill="{t["muted"]}">'
             f'Mac + home server · tokens include cache reads · prices from ccusage'
             f'{" · contributions from GitHub" if commits else ""}</text>')
    lx = width - pad - (5 * pitch) - 60
    s.append(f'<text x="{lx - 4}" y="{ly + 9}" font-size="10" text-anchor="end" fill="{t["muted"]}">Less</text>')
    pal = PROVIDERS[0][3] if theme == "light" else PROVIDERS[0][4]
    legend_pal = pal
    for i, c in enumerate([t["empty"]] + pal):
        s.append(f'<rect x="{lx + i * pitch}" y="{ly}" width="{cell}" height="{cell}" rx="2" fill="{c}"/>')
    s.append(f'<text x="{lx + 5 * pitch + 2}" y="{ly + 9}" font-size="10" fill="{t["muted"]}">More</text>')

    # Top layer, one group per day: hovering that day in any row outlines the
    # same day in every row and opens one bubble comparing all rows. The bubble
    # is laid out for the first row and moved down by CSS to the hovered row.
    by_day: dict[dt.date, list] = {}
    for tip in tips:
        by_day.setdefault(tip[-1], []).append(tip)
    bw = 238
    for d, cells in by_day.items():
        cells.sort()
        bh = 30 + 17 * len(cells)
        x0, y_first = cells[0][1], cells[0][2] - cells[0][0] * (block_h + block_gap)
        bx = min(max(x0 + cell / 2 - bw / 2, 4), width - bw - 4)
        by = y_first - bh - 8
        g = ['<g class="day">']
        for row, x, y, *_ in cells:
            g.append(f'<rect class="ring" x="{x - 1.5}" y="{y - 1.5}" width="{cell + 3}" height="{cell + 3}" '
                     f'rx="3" fill="none" stroke="#f0f6fc" stroke-width="1.5"/>')
        for row, x, y, *_ in cells:
            g.append(f'<rect class="r{row}" x="{x}" y="{y}" width="{cell}" height="{cell}" fill="transparent"/>')
        g.append(f'<g class="bubble"><rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="6" fill="#2a313c" stroke="#3d444d"/>'
                 f'<text x="{bx + 12}" y="{by + 19}" font-size="11.5" font-weight="600" fill="#f0f6fc">'
                 f'{d.strftime("%a, %b %-d, %Y")}</text>')
        for i, (row, x, y, name, colour, v, c, _) in enumerate(cells):
            ly = by + 38 + 17 * i
            if c is None:
                value = (f"{v} contribution" + ("" if v == 1 else "s")) if v > 0 else "—"
            else:
                value = f"{human_tokens(v)} tokens · {human_cost(c)}" if v > 0 else "—"
            g.append(f'<circle cx="{bx + 16}" cy="{ly - 4}" r="3.5" fill="{colour}"/>'
                     f'<text x="{bx + 26}" y="{ly}" font-size="10.5" fill="#9198a1">{name}</text>'
                     f'<text x="{bx + bw - 12}" y="{ly}" font-size="10.5" text-anchor="end" fill="#f0f6fc">{value}</text>')
        g.append('</g></g>')
        s.append("".join(g))
    s.append("</svg>")
    return "\n".join(s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="20260601")
    ap.add_argument("--no-k8", action="store_true")
    args = ap.parse_args()

    hosts = [None] if args.no_k8 else [None, "k8"]
    days = collect(args.since, hosts)
    start = dt.datetime.strptime(args.since, "%Y%m%d").date()
    end = dt.date.today()
    commits = github_contributions(start, end)
    out = ROOT / "assets"
    out.mkdir(exist_ok=True)
    for theme, name in (("light", "ai-usage.svg"), ("dark", "ai-usage-dark.svg"), ("full", "ai-usage-full.svg")):
        # The GitHub row only lives in the full-tab viewer, not in the README images
        (out / name).write_text(render(days, start, end, theme, commits if theme == "full" else None))
    tot = {p[0]: sum(d.get(p[0], {}).get("cost", 0) for d in days.values()) for p in PROVIDERS}
    print("wrote", out / "ai-usage.svg", "ai-usage-dark.svg and ai-usage-full.svg")
    print({k: round(v) for k, v in tot.items()})


if __name__ == "__main__":
    main()
