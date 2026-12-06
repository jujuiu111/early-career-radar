"""Run a bounded scan and regenerate the README from Git-backed state."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import html
import json
from pathlib import Path
import re
import signal
from urllib.parse import quote
from zoneinfo import ZoneInfo

from radar.opportunities import merge, prepare
from radar.sources import board_id, board_snapshot, directory_snapshot, discover_board, program_snapshot


STATE = Path("data/state.json")
CONFIG = Path("config/sources.json")
README = Path("README.md")
START = "<!-- radar:start -->"
END = "<!-- radar:end -->"
PACIFIC = ZoneInfo("America/Los_Angeles")


BAY_AREA = re.compile(
    r"\b(?:san francisco|bay area|silicon valley|berkeley|oakland|emeryville|alameda|"
    r"san jose|santa clara|sunnyvale|cupertino|mountain view|palo alto|menlo park|"
    r"redwood city|san mateo|foster city|burlingame|south san francisco|san bruno|"
    r"fremont|milpitas|san leandro|hayward|walnut creek|san ramon|pleasanton|"
    r"san rafael|richmond(?:,? ca(?:lifornia)?))\b|\bsf(?:,? ca)?$",
    re.I,
)


def is_local_startup(company, max_size):
    size = company.get("size")
    return (type(size) is int and 0 < size <= max_size
            and bool(BAY_AREA.search(company.get("location") or "")))


def focused_boards(config, state):
    configured = {board_id(board): board for board in config["boards"]}
    discovered = state.get("boards", {})
    max_size = config.get("bay_area_max_team_size")
    if max_size is None:
        return configured, discovered
    companies = state.get("companies", {}).values()
    profiles = {company["source"]: company for company in companies}
    local_keys = {company.get("board") for company in companies if is_local_startup(company, max_size)}
    return (
        {key: board for key, board in configured.items()
         if is_local_startup(profiles.get(board.get("profile"), board), max_size)},
        {key: board for key, board in discovered.items() if key in local_keys},
    )


def scan(state, config, now):
    today = now.astimezone(PACIFIC).date()
    stamp = now.isoformat()
    records = state.setdefault("records", {})
    companies = state.setdefault("companies", {})
    health = state.setdefault("sources", {})
    boards, local_discovered = focused_boards(config, state)
    discovered = state.setdefault("boards", {})
    panels = {**local_discovered, **boards}
    extra = sorted(local_discovered.keys() - boards.keys(),
                   key=lambda key: (health.get(key, {}).get("attempt", ""), key))
    selected = {key: panels[key] for key in [*boards, *extra[:6]]}
    max_size = config.get("bay_area_max_team_size")
    new_ids = set()
    duplicate_count = 0
    successes = 0

    def submit(executor, key, callback, *args):
        health.setdefault(key, {})["attempt"] = stamp
        return executor.submit(callback, *args)

    def result(key, future):
        nonlocal successes
        source = health[key]
        try:
            value, headers = future.result()
        except Exception as error:
            source["error"] = f"{type(error).__name__}: {error}"[:220]
            print(json.dumps({"source": key, "status": "error", "detail": source["error"]}))
            return False, None
        source.update(success=stamp, headers=headers or {})
        source.pop("error", None)
        successes += 1
        print(json.dumps({"source": key, "status": "ok"}))
        return True, value

    def collect(key, rows):
        nonlocal duplicate_count
        active = {row["external_id"] for row in rows}
        ids_before = set(records)
        for row in rows:
            record_id = merge(records, row, key, stamp, active)
            if record_id in ids_before:
                duplicate_count += 1
            if record_id not in ids_before:
                new_ids.add(record_id)
        health[key]["active"] = sorted(active)

    def board_rows(board, conditional):
        rows, headers = board_snapshot(board, conditional)
        if rows is None:
            return None, headers
        return [record for row in rows if (record := prepare(row, config["graduation_year"], today))], headers

    def program_rows(program):
        return [prepare(program_snapshot(program, today), config["graduation_year"], today)], {}

    with ThreadPoolExecutor(max_workers=12) as executor:
        futures = {
            key: submit(executor, key, board_rows, board, health.get(key, {}).get("headers"))
            for key, board in selected.items()
        }
        for program in config["programs"]:
            key = f"program:{program['kind']}"
            futures[key] = submit(executor, key, program_rows, program)
        directories = {
            url: submit(executor, url, directory_snapshot, url, health.get(url, {}).get("headers"))
            for url in config["directories"]
        }
        # Only revisit a startup after the remaining companies have had a turn.
        candidates = sorted(companies.items(), key=lambda item: (
            not item[1].get("hiring_signal"), item[1].get("checked", ""), item[0],
        ))
        unchecked = [
            (url, company) for url, company in candidates
            if not company.get("board")
            and (max_size is None or is_local_startup(company, max_size))
        ]
        checked = {
            url: executor.submit(discover_board, company)
            for url, company in unchecked[:8]
        }
        for key, future in futures.items():
            ok, rows = result(key, future)
            if ok and rows is not None:
                collect(key, rows)
        for url, future in directories.items():
            ok, entries = result(url, future)
            if ok:
                for company in entries:
                    website = company["website"]
                    companies.setdefault(website, {}).update(company)
        for url, future in checked.items():
            company = companies[url]
            company["checked"] = stamp
            try:
                board = future.result()
            except (OSError, ValueError) as error:
                company["check_error"] = type(error).__name__
                continue
            company.pop("check_error", None)
            if board:
                company["board"] = board_id(board)
                discovered[board_id(board)] = board

    state["last_attempt"] = stamp
    if successes:
        state["last_success"] = stamp
    state["duplicates"] = state.get("duplicates", 0) + duplicate_count
    active, upcoming = current_records(state, now, config)
    # Deliver once when an opportunity first becomes viewable, including when a program opens.
    latest = []
    displayed = state.setdefault("displayed", [])
    seen = set(displayed)
    if successes:
        latest = [key for key, _ in active if key not in seen]
        state["latest"] = latest[:15]
        displayed.extend(latest)
    print(json.dumps({
        "new_records": len(new_ids), "newly_displayed": len(latest),
        "active": len(active), "upcoming": len(upcoming), "duplicates": duplicate_count,
        "sources_ok": successes, "sources_attempted": len(futures) + len(directories),
    }))


def current_records(state, now, config=None):
    local_sources = None
    if config and config.get("bay_area_max_team_size") is not None:
        configured, discovered = focused_boards(config, state)
        local_sources = configured.keys() | discovered.keys()
    health = state["sources"]
    active_ids = {source: set(info.get("active", [])) for source, info in health.items()}
    fresh = {
        source for source, info in health.items() if info.get("success")
        and now - datetime.fromisoformat(info["success"]) <= timedelta(hours=48)
    }
    today = now.astimezone(PACIFIC).date().isoformat()
    active, upcoming = [], []
    for key, record in state["records"].items():
        aliases = [
            row for row in record["aliases"].values() if row["source"] in fresh
            and row["external_id"] in active_ids[row["source"]]
            and row.get("deadline", today) >= today
            and row["status"] != "closed"
            and (local_sources is None or row["category"] != "Jobs"
                 or (row["source"] in local_sources and BAY_AREA.search(row["location"])))
        ]
        if not aliases:
            continue
        row = max(aliases, key=lambda item: (item["official"], item["eligibility"] == "Ineligible", item["score"]))
        if row["eligibility"] == "Ineligible":
            continue
        (upcoming if row["status"] == "upcoming" else active).append((key, row))
    order = lambda pair: (-pair[1]["score"], pair[1]["company"], pair[0])
    return sorted(active, key=order), sorted(upcoming, key=order)


def cell(value):
    value = html.escape(" ".join(str(value).split())[:260], quote=False)
    return re.sub(r"([\\|\[\]`*_])", r"\\\1", value)


def table(rows):
    if not rows:
        return "No matching opportunities."
    lines = [
        "| Organization | Opportunity | Location | Eligibility | Score | Deadline |",
        "| --- | --- | --- | --- | ---: | --- |",
    ]
    for row in rows:
        url = quote(row["url"], safe=":/?&=%+#@;,")
        evidence = f" — {cell(row['evidence'])}" if row["evidence"] else ""
        lines.append(
            f"| {cell(row['company'])} | [{cell(row['title'])}]({url}) | "
            f"{cell(row['location'])} | {row['eligibility']}{evidence} | "
            f"{row['score']} | {row.get('deadline', '—')} |"
        )
    return "\n".join(lines)


def render(state, now, config=None):
    active, upcoming = current_records(state, now, config)
    rows = [row for _, row in active]
    latest = set(state.get("latest", []))
    today = now.astimezone(PACIFIC).date()
    horizon = (today + timedelta(days=14)).isoformat()
    last = state.get("last_success")
    last_scan = datetime.fromisoformat(last).astimezone(PACIFIC).strftime("%Y-%m-%d %I:%M %p %Z") if last else "Pending"
    max_size = (config or {}).get("bay_area_max_team_size")
    companies = list(state["companies"].values())
    if max_size is not None:
        companies = [company for company in companies if is_local_startup(company, max_size)]
    sections = [
        f"Last scan with a successful source: **{last_scan}**",
        f"**{len(active)}** active opportunities · **{len(companies)}** startups in scope · "
        f"**{len(state['sources'])}** sources attempted · **{state['duplicates']}** repeat observations merged",
    ]
    for heading, entries in [
        ("New in the latest scan", [row for key, row in active if key in latest]),
        ("Bay Area startup openings" if max_size is not None else "Highest-ranked active opportunities",
         [row for row in rows if row["category"] == "Jobs"] if max_size is not None else rows),
        ("Undergraduate research and early-career programs", [
            row for row in rows if row["category"] != "Jobs" or re.search(r"research|fellow|apprentice", row["title"], re.I)
        ]),
        ("Upcoming program cycles", [row for _, row in upcoming]),
        ("Deadlines in the next 14 days", [row for row in rows if row.get("deadline", "9999") <= horizon]),
    ]:
        sections.append(f"## {heading}\n\n{table(entries[:15])}")
    technical = re.compile(r"\b(?:ai|agents?|data|analytics|robotics|machine learning|developer tools)\b", re.I)
    leads = sorted(companies, key=lambda company: (
        not company.get("hiring_signal"),
        not technical.search(company.get("description") or ""),
        not company.get("board"),
        company["company"].casefold(),
    ))[:20]
    if leads:
        heading = "Small Bay Area startups to watch" if max_size is not None else "Startup discovery"
        sections.append(f"## {heading}\n\nCompany profiles and directory-reported team sizes. "
                        "Check the company’s careers page for current openings.\n\n" + "\n".join(
            f"- [{cell(company['company'])}]({quote(company['source'], safe=':/-')}) · "
            f"{cell(company['batch'])} · {cell(company['size'] or 'Unknown')} team size · "
            f"{cell(company['description'] or company['industry'] or '')}"
            for company in leads
        ))
    errors = [(source, info) for source, info in state["sources"].items() if info.get("error")]
    sections.append("## Source health\n\n" + (
        "\n".join(f"- `{source}` · {cell(info['error'])}" for source, info in sorted(errors)[:20])
        if errors else "All attempted sources responded successfully."
    ))
    return "\n\n".join(sections)


def main():
    signal.alarm(80)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = datetime.now(timezone.utc)
    config = json.loads(CONFIG.read_text())
    scan(state, config, now)
    before, separator, remainder = README.read_text().partition(START)
    _, end, after = remainder.partition(END)
    if not separator or not end:
        raise ValueError("README markers missing")
    README.write_text(f"{before}{START}\n\n{render(state, now, config)}\n\n{END}{after}")
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    temporary.replace(STATE)


if __name__ == "__main__":
    main()
