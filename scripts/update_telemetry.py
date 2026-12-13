#!/usr/bin/env python3
"""
Daily GitHub Telemetry SVG Updater for mdansarijaved/mdansarijaved.

Zero external dependencies (Python 3 stdlib only).
- Fetches live 53-week contribution calendar (including private/restricted contribution counts
  exposed on the public profile) and yearly contribution velocity.
- When GH_STATS_TOKEN (with `repo` scope) is provided, also refreshes private + public repository
  count and full language byte allocations into scripts/telemetry-baseline.json.
- When running under GitHub Actions' default zero-config GITHUB_TOKEN, updates daily contribution
  counts, active days, peak/day, yearly velocity, and the 371-cell 53x7 matrix live every day while
  preserving private-repo counts & language byte shares from telemetry-baseline.json.
- Regenerates assets/telemetry-dark.svg and assets/telemetry-light.svg in 100% pure monospace
  ("Chrome // Crimson // Mono" design system) and validates strict XML.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import math
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
BASELINE_PATH = ROOT / "scripts" / "telemetry-baseline.json"
USERNAME = "mdansarijaved"

MONO = "'JetBrains Mono', 'SF Mono', 'Geist Mono', ui-monospace, Menlo, Monaco, Consolas, monospace"

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "ink": "#F1F7F4",
        "ink_chrome": "#CEECE0",
        "sub": "#8FA099",
        "muted": "#5C6B65",
        "rule": "#1F2925",
        "chrome_hi": "#96C2B0",
        "card_top": "#0E1312",
        "card_bot": "#070A0A",
        "card_header": "#121917",
        "card_border": "#24312C",
        "crimson": "#C91512",
        "badge_text": "#F6FBF8",
        "hm_0": "#121917",
        "hm_1": "#243A32",
        "hm_2": "#639984",
        "hm_3": "#C91512",
        "hm_4": "#E4FFF2",
        "lang_ts": "#C91512",
        "lang_js": "#A9D9C6",
        "lang_css": "#597F70",
        "lang_swift": "#E8FFF4",
        "lang_go": "#334A41",
    },
    "light": {
        "ink": "#0A0E0D",
        "ink_chrome": "#1C2B25",
        "sub": "#46524C",
        "muted": "#727C77",
        "rule": "#D7D1C4",
        "chrome_hi": "#5A756B",
        "card_top": "#FAF8F3",
        "card_bot": "#EFE9DF",
        "card_header": "#EAE3D6",
        "card_border": "#CFC8BC",
        "crimson": "#C91512",
        "badge_text": "#FAF8F4",
        "hm_0": "#E5DFD2",
        "hm_1": "#BFC9C2",
        "hm_2": "#6B8E80",
        "hm_3": "#C91512",
        "hm_4": "#0B0F0E",
        "lang_ts": "#C91512",
        "lang_js": "#4E6E62",
        "lang_css": "#829B90",
        "lang_swift": "#0B0F0E",
        "lang_go": "#B7B1A3",
    },
}


def http_get(url: str, token: str | None = None) -> str:
    headers = {
        "User-Agent": "mdansarijaved-telemetry-sync/2.0",
        "Accept": "text/html,application/json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8")


def graphql_query(query: str, token: str) -> dict:
    payload = json.dumps({"query": query}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "mdansarijaved-telemetry-sync/2.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_public_contributions_html(year: int | None = None) -> tuple[int, list[list[dict]]]:
    """
    Parses https://github.com/users/<user>/contributions which honors the user's
    'Include private contributions on my profile' setting without requiring a PAT.
    Returns (total_contributions, weeks_grid[week_idx][day_idx]).
    """
    if year is None:
        url = f"https://github.com/users/{USERNAME}/contributions"
    else:
        url = f"https://github.com/users/{USERNAME}/contributions?from={year}-01-01&to={year}-12-31"
    page = http_get(url)

    # Extract header total e.g. "1,091\n contributions\n in the last year" or "in 2026"
    m_tot = re.search(r"([\d,]+)\s+contributions?\s+in\s+", page)
    header_total = int(m_tot.group(1).replace(",", "")) if m_tot else 0

    # Map id -> count from <tool-tip ... for="contribution-day-component-D-W" ...>Text</tool-tip>
    counts_by_id: dict[str, int] = {}
    for m in re.finditer(
        r'<tool-tip[^>]*\bfor="(contribution-day-component-\d+-\d+)"[^>]*>([^<]+)</tool-tip>',
        page,
    ):
        cid, text = m.group(1), m.group(2).strip()
        mc = re.match(r"([\d,]+)\s+contributions?", text)
        counts_by_id[cid] = int(mc.group(1).replace(",", "")) if mc else 0

    # Extract all <td ... data-date="YYYY-MM-DD" id="contribution-day-component-D-W" ...>
    cells_by_week: dict[int, list[tuple[int, str, int]]] = {}
    for m in re.finditer(
        r'<td[^>]*\bdata-date="(\d{4}-\d{2}-\d{2})"[^>]*\bid="(contribution-day-component-(\d+)-(\d+))"',
        page,
    ):
        date_str, cid, d_str, w_str = m.group(1), m.group(2), m.group(3), m.group(4)
        d_idx, w_idx = int(d_str), int(w_str)
        cnt = counts_by_id.get(cid, 0)
        cells_by_week.setdefault(w_idx, []).append((d_idx, date_str, cnt))

    weeks: list[list[dict]] = []
    for w_idx in sorted(cells_by_week.keys()):
        col = sorted(cells_by_week[w_idx], key=lambda item: item[0])
        weeks.append([{"date": dt_s, "contributionCount": c} for _, dt_s, c in col])

    summed = sum(d["contributionCount"] for w in weeks for d in w)
    total = max(header_total, summed)
    return total, weeks


def collect_telemetry() -> dict:
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    pat = os.environ.get("GH_STATS_TOKEN", "").strip()
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    now_utc = dt.datetime.now(dt.timezone.utc)
    cur_year = now_utc.year

    # 1. Always fetch 53-week rolling calendar + current/recent year totals from public profile endpoint
    #    (guaranteed to include private contributions enabled on profile).
    total_12m, weeks = fetch_public_contributions_html(year=None)

    yearly: dict[str, int] = dict(baseline.get("yearly_historical", {}))
    # Refresh last 2 years dynamically so year rollovers (2026 -> 2027 -> ...) stay 100% live
    for y in range(max(2025, cur_year - 1), cur_year + 1):
        y_tot, _ = fetch_public_contributions_html(year=y)
        yearly[str(y)] = max(y_tot, yearly.get(str(y), 0) if y < cur_year else y_tot)

    owned_repos = int(baseline.get("owned_repos_floor", 78))
    lang_bytes: dict[str, int] = dict(baseline.get("language_bytes", {}))

    # 2. If a user-scoped PAT (GH_STATS_TOKEN) is present, query GraphQL for exact private+public repos & languages
    active_token = pat or gh_token
    if pat:
        q = f'''query {{
          viewer {{ login }}
          user(login: "{USERNAME}") {{
            repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {{
              totalCount
              nodes {{
                languages(first: 10, orderBy: {{field: SIZE, direction: DESC}}) {{
                  edges {{ size node {{ name }} }}
                }}
              }}
            }}
            contributionsCollection {{
              contributionCalendar {{
                totalContributions
                weeks {{ contributionDays {{ date contributionCount }} }}
              }}
            }}
          }}
        }}'''
        res = graphql_query(q, pat)
        if "data" in res and res["data"].get("user"):
            u = res["data"]["user"]
            viewer_login = (res["data"].get("viewer") or {}).get("login", "")
            gql_cal = u["contributionsCollection"]["contributionCalendar"]
            if gql_cal["totalContributions"] >= total_12m:
                total_12m = gql_cal["totalContributions"]
                weeks = [w["contributionDays"] for w in gql_cal["weeks"]]

            if viewer_login.lower() == USERNAME.lower():
                new_repos = u["repositories"]["totalCount"]
                new_langs: dict[str, int] = {}
                for r in u["repositories"]["nodes"]:
                    for edge in r["languages"]["edges"]:
                        n = edge["node"]["name"]
                        new_langs[n] = new_langs.get(n, 0) + edge["size"]
                if new_repos >= owned_repos and sum(new_langs.values()) > 0:
                    owned_repos = new_repos
                    lang_bytes = new_langs
                    baseline["owned_repos_floor"] = owned_repos
                    baseline["language_bytes"] = lang_bytes
                    baseline["yearly_historical"] = {k: v for k, v in yearly.items() if int(k) < cur_year}
                    BASELINE_PATH.write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    else:
        # Even without PAT, check public user REST endpoint so new public repos increment owned_repos!
        try:
            u_json = json.loads(http_get(f"https://api.github.com/users/{USERNAME}", token=active_token or None))
            pub_now = int(u_json.get("public_repos", 0))
            pub_seed = int(baseline.get("public_repos_at_seed", 4))
            if pub_now > pub_seed:
                owned_repos = int(baseline.get("owned_repos_floor", 78)) + (pub_now - pub_seed)
        except Exception:
            pass

    # Keep most recent 53 weeks for exact SVG grid width
    if len(weeks) > 53:
        weeks = weeks[-53:]

    all_days = [d for w in weeks for d in w]
    active_days = sum(1 for d in all_days if d["contributionCount"] > 0)
    peak_day = max((d["contributionCount"] for d in all_days), default=0)
    all_time = sum(yearly.values())

    return {
        "sync_date": now_utc.strftime("%Y-%m-%d"),
        "cur_year": cur_year,
        "total_12m": total_12m,
        "all_time": max(all_time, total_12m),
        "active_days": active_days,
        "peak_day": peak_day,
        "owned_repos": owned_repos,
        "weeks": weeks,
        "yearly": yearly,
        "lang_bytes": lang_bytes,
    }


def mini_chrome_sparkle(cx: float, cy: float, r_long: float, r_short: float, grad_light: str, grad_dark: str) -> str:
    pts = [
        (-90, r_long, r_short * 0.36),
        (0, r_long, r_short * 0.36),
        (90, r_long, r_short * 0.36),
        (180, r_long, r_short * 0.36),
        (-45, r_short, r_short * 0.22),
        (45, r_short, r_short * 0.22),
        (135, r_short, r_short * 0.22),
        (-135, r_short, r_short * 0.22),
    ]
    out = []
    for deg, length, w in pts:
        rad = math.radians(deg)
        perp = rad + math.pi / 2.0
        tx, ty = cx + math.cos(rad) * length, cy + math.sin(rad) * length
        b1x, b1y = cx + math.cos(perp) * w, cy + math.sin(perp) * w
        b2x, b2y = cx - math.cos(perp) * w, cy - math.sin(perp) * w
        out.append(f'<polygon points="{cx:.1f},{cy:.1f} {b1x:.1f},{b1y:.1f} {tx:.1f},{ty:.1f}" fill="{grad_dark}" />')
        out.append(f'<polygon points="{cx:.1f},{cy:.1f} {tx:.1f},{ty:.1f} {b2x:.1f},{b2y:.1f}" fill="{grad_light}" />')
    out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{max(1.3, r_long * 0.14):.1f}" fill="#FFFFFF" />')
    return "".join(out)


def render_telemetry_svg(theme_name: str, t: dict[str, str], data: dict) -> str:
    p = f"tel-{theme_name}"
    spark_hdr = mini_chrome_sparkle(594, 18.5, 7.2, 3.2, "#E4FFF2", t["crimson"])

    tot_bytes = sum(data["lang_bytes"].values()) or 1
    ts_pct = data["lang_bytes"].get("TypeScript", 0) / tot_bytes * 100.0
    js_pct = data["lang_bytes"].get("JavaScript", 0) / tot_bytes * 100.0
    css_pct = data["lang_bytes"].get("CSS", 0) / tot_bytes * 100.0
    swift_pct = data["lang_bytes"].get("Swift", 0) / tot_bytes * 100.0
    go_other_pct = max(0.0, 100.0 - (ts_pct + js_pct + css_pct + swift_pct))

    # 53x7 Contribution Heatmap Cells
    cells = []
    start_x, start_y, pitch, size = 22.0, 132.0, 9.2, 6.8
    for w_idx, week_days in enumerate(data["weeks"]):
        for d_idx, day in enumerate(week_days):
            cnt = day["contributionCount"]
            if cnt == 0:
                fill = t["hm_0"]
            elif cnt <= 2:
                fill = t["hm_1"]
            elif cnt <= 6:
                fill = t["hm_2"]
            elif cnt <= 14:
                fill = t["hm_3"]
            else:
                fill = t["hm_4"]
            cells.append(
                f'<rect x="{start_x + w_idx * pitch:.1f}" y="{start_y + d_idx * pitch:.1f}" width="{size}" height="{size}" fill="{fill}" />'
            )
    heatmap_svg = "\n      ".join(cells)

    lx, ly = 456.0, 110.5
    legend = "".join(
        f'<rect x="{lx + i * 9.5:.1f}" y="{ly}" width="6.8" height="6.8" fill="{t[f"hm_{i}"]}" />'
        for i in range(5)
    )

    # Stacked horizontal language bar
    bar_x, bar_w = 560.0, 258.0
    segments = [
        (ts_pct, t["lang_ts"]),
        (js_pct, t["lang_js"]),
        (css_pct, t["lang_css"]),
        (swift_pct, t["lang_swift"]),
        (go_other_pct, t["lang_go"]),
    ]
    seg_rects = []
    cur_x = bar_x
    for pct, col in segments:
        sw = max(2.0, bar_w * (pct / 100.0))
        if cur_x + sw > bar_x + bar_w:
            sw = (bar_x + bar_w) - cur_x
        seg_rects.append(f'<rect x="{cur_x:.1f}" y="131" width="{max(0.0, sw - 1.2):.1f}" height="10" fill="{col}" />')
        cur_x += sw
    lang_bar_svg = "".join(seg_rects)

    # Last 4 years velocity strip
    cy = data["cur_year"]
    years_4 = [str(y) for y in range(cy - 3, cy + 1)]
    vel_parts = []
    for idx, y_str in enumerate(years_4):
        val = data["yearly"].get(y_str, 0)
        if idx == len(years_4) - 1:
            vel_parts.append(f'{y_str}[<tspan fill="{t["crimson"]}" font-weight="700">{val:,} ▲</tspan>]')
        else:
            vel_parts.append(f'{y_str}[<tspan fill="{t["ink"]}">{val:,}</tspan>]')
    vel_svg = " · ".join(vel_parts)

    sync_label = html.escape(f"DAILY_SYNC :: {data['sync_date']} UTC")

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 248" width="840" height="248" fill="none">
  <defs>
    <linearGradient id="{p}-bg" x1="0" y1="36" x2="840" y2="248" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="{t["card_top"]}" />
      <stop offset="100%" stop-color="{t["card_bot"]}" />
    </linearGradient>
    <linearGradient id="{p}-bevel" x1="0" y1="0" x2="420" y2="0" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="{t["crimson"]}" />
      <stop offset="48%" stop-color="{t["chrome_hi"]}" />
      <stop offset="100%" stop-color="{t["card_border"]}" />
    </linearGradient>
    <clipPath id="{p}-clip">
      <polygon points="0.5,0.5 825.5,0.5 839.5,14.5 839.5,247.5 0.5,247.5" />
    </clipPath>
  </defs>

  <g clip-path="url(#{p}-clip)">
    <rect x="0" y="0" width="840" height="248" fill="url(#{p}-bg)" />

    <!-- Top Recessed Console Header -->
    <rect x="0" y="0" width="840" height="37" fill="{t["card_header"]}" />
    <line x1="0" y1="37.5" x2="840" y2="37.5" stroke="{t["rule"]}" stroke-width="1" />

    <rect x="20" y="10.5" width="34" height="16" fill="{t["crimson"]}" />
    <text x="37" y="22" text-anchor="middle" fill="{t["badge_text"]}" font-family="{MONO}" font-size="9.5" font-weight="700" letter-spacing="1.0">02</text>
    <text x="64" y="22.5" fill="{t["ink"]}" font-family="{MONO}" font-size="10.5" font-weight="700" letter-spacing="1.9">GITHUB_TELEMETRY // @MDANSARIJAVED</text>

    {spark_hdr}
    <text x="820" y="22.5" text-anchor="end" fill="{t["muted"]}" font-family="{MONO}" font-size="9.0" font-weight="600" letter-spacing="1.2">{sync_label}</text>

    <!-- Row 1: 4-Column KPI Telemetry Readout -->
    <line x1="215.5" y1="38" x2="215.5" y2="97" stroke="{t["rule"]}" stroke-width="1" />
    <line x1="425.5" y1="38" x2="425.5" y2="97" stroke="{t["rule"]}" stroke-width="1" />
    <line x1="635.5" y1="38" x2="635.5" y2="97" stroke="{t["rule"]}" stroke-width="1" />
    <line x1="0" y1="97.5" x2="840" y2="97.5" stroke="{t["rule"]}" stroke-width="1" />

    <text x="22" y="56" fill="{t["muted"]}" font-family="{MONO}" font-size="8.8" font-weight="600" letter-spacing="1.2">CONTRIBUTIONS [12M]</text>
    <text x="22" y="83" fill="{t["ink"]}" font-family="{MONO}" font-size="22" font-weight="800" letter-spacing="-0.8">{data["total_12m"]:,}</text>
    <text x="198" y="81" text-anchor="end" fill="{t["crimson"]}" font-family="{MONO}" font-size="9" font-weight="700" letter-spacing="0.4">{data["all_time"]:,} TOTAL</text>

    <text x="232" y="56" fill="{t["muted"]}" font-family="{MONO}" font-size="8.8" font-weight="600" letter-spacing="1.2">ACTIVE_DAYS [53W]</text>
    <text x="232" y="83" fill="{t["ink"]}" font-family="{MONO}" font-size="22" font-weight="800" letter-spacing="-0.8">{data["active_days"]}</text>
    <text x="408" y="81" text-anchor="end" fill="{t["ink_chrome"]}" font-family="{MONO}" font-size="9" font-weight="600" letter-spacing="0.4">PEAK {data["peak_day"]}/DAY</text>

    <text x="442" y="56" fill="{t["muted"]}" font-family="{MONO}" font-size="8.8" font-weight="600" letter-spacing="1.2">OWNED_REPOSITORIES</text>
    <text x="442" y="83" fill="{t["ink"]}" font-family="{MONO}" font-size="22" font-weight="800" letter-spacing="-0.8">{data["owned_repos"]}</text>
    <text x="618" y="81" text-anchor="end" fill="{t["muted"]}" font-family="{MONO}" font-size="9" font-weight="600" letter-spacing="0.4">SINCE AUG_21</text>

    <text x="652" y="56" fill="{t["crimson"]}" font-family="{MONO}" font-size="8.8" font-weight="700" letter-spacing="1.2">TS + JS_DOMINANCE</text>
    <text x="652" y="83" fill="{t["ink_chrome"]}" font-family="{MONO}" font-size="22" font-weight="800" letter-spacing="-0.8">{ts_pct + js_pct:.1f}%</text>
    <text x="820" y="81" text-anchor="end" fill="{t["muted"]}" font-family="{MONO}" font-size="9" font-weight="600" letter-spacing="0.4">+SWIFT / GO</text>

    <!-- Row 2 Split Bay -->
    <line x1="536.5" y1="98" x2="536.5" y2="248" stroke="{t["rule"]}" stroke-width="1" />

    <text x="22" y="117" fill="{t["muted"]}" font-family="{MONO}" font-size="8.8" font-weight="600" letter-spacing="1.3">53_WEEK_COMMIT_MATRIX // DAILY_DENSITY</text>
    <text x="448" y="117" text-anchor="end" fill="{t["muted"]}" font-family="{MONO}" font-size="8.2" font-weight="600" letter-spacing="1.0">LOW</text>
    {legend}
    <text x="507" y="117" fill="{t["muted"]}" font-family="{MONO}" font-size="8.2" font-weight="600" letter-spacing="1.0">MAX</text>

    <g>
      {heatmap_svg}
    </g>

    <text x="22" y="229" fill="{t["muted"]}" font-family="{MONO}" font-size="9" font-weight="600" letter-spacing="0.6">VELOCITY :: {vel_svg}</text>

    <text x="560" y="117" fill="{t["muted"]}" font-family="{MONO}" font-size="8.8" font-weight="600" letter-spacing="1.3">LANGUAGE_SHARE // BYTES</text>
    {lang_bar_svg}

    <rect x="560" y="153" width="6" height="6" fill="{t["lang_ts"]}" />
    <text x="573" y="159.5" fill="{t["ink"]}" font-family="{MONO}" font-size="9.6" font-weight="600">TYPESCRIPT</text>
    <text x="818" y="159.5" text-anchor="end" fill="{t["ink"]}" font-family="{MONO}" font-size="9.6" font-weight="700">{ts_pct:.1f}%</text>

    <rect x="560" y="171" width="6" height="6" fill="{t["lang_js"]}" />
    <text x="573" y="177.5" fill="{t["ink"]}" font-family="{MONO}" font-size="9.6" font-weight="600">JAVASCRIPT</text>
    <text x="818" y="177.5" text-anchor="end" fill="{t["ink_chrome"]}" font-family="{MONO}" font-size="9.6" font-weight="600">{js_pct:.1f}%</text>

    <rect x="560" y="189" width="6" height="6" fill="{t["lang_css"]}" />
    <text x="573" y="195.5" fill="{t["sub"]}" font-family="{MONO}" font-size="9.6" font-weight="500">CSS / UI</text>
    <text x="818" y="195.5" text-anchor="end" fill="{t["sub"]}" font-family="{MONO}" font-size="9.6" font-weight="500">{css_pct:.1f}%</text>

    <rect x="560" y="207" width="6" height="6" fill="{t["lang_swift"]}" />
    <text x="573" y="213.5" fill="{t["sub"]}" font-family="{MONO}" font-size="9.6" font-weight="500">SWIFT</text>
    <text x="818" y="213.5" text-anchor="end" fill="{t["sub"]}" font-family="{MONO}" font-size="9.6" font-weight="500">{swift_pct:.1f}%</text>

    <rect x="560" y="225" width="6" height="6" fill="{t["lang_go"]}" />
    <text x="573" y="231.5" fill="{t["sub"]}" font-family="{MONO}" font-size="9.6" font-weight="500">GO / OTHER</text>
    <text x="818" y="231.5" text-anchor="end" fill="{t["sub"]}" font-family="{MONO}" font-size="9.6" font-weight="500">{go_other_pct:.1f}%</text>
  </g>

  <polygon points="0.5,0.5 825.5,0.5 839.5,14.5 839.5,247.5 0.5,247.5" stroke="{t["card_border"]}" stroke-width="1" fill="none" />
  <line x1="1" y1="0.5" x2="420" y2="0.5" stroke="url(#{p}-bevel)" stroke-width="1.6" />
</svg>
'''


def main() -> None:
    data = collect_telemetry()
    ASSETS.mkdir(parents=True, exist_ok=True)
    for mode, palette in THEMES.items():
        svg_str = render_telemetry_svg(mode, palette, data)
        ET.fromstring(svg_str)  # Strict XML validation before writing
        (ASSETS / f"telemetry-{mode}.svg").write_text(svg_str, encoding="utf-8")

    print(
        f"Synced telemetry ({data['sync_date']}): "
        f"12M={data['total_12m']:,} | AllTime={data['all_time']:,} | "
        f"ActiveDays={data['active_days']} | Peak={data['peak_day']} | Repos={data['owned_repos']}"
    )


if __name__ == "__main__":
    main()
