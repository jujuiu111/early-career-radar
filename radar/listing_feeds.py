"""Read public job listings and keep their original application and source links."""

from datetime import datetime, timedelta
from html import unescape
import json
import re
from urllib.parse import urlencode, urljoin, urlsplit

from radar.opportunities import ENTRY, canonical_url
from radar.sources import Page, fetch, page_allowed


YC = "https://www.ycombinator.com"
HN_API = "https://hn.algolia.com/api/v1/"


def listing(company, title, location, url, identity, provenance, **fields):
    return dict(
        company=company, title=title, location=location, url=canonical_url(url),
        external_id=identity, listing_source=provenance, category="Jobs", status="open",
        posted=None, cycle="", description="", official=False, **fields,
    )


def yc_listings(body, provenance):
    match = re.search(r'\bdata-page="([^"]+)"', body)
    if not match:
        raise ValueError("YC listing data missing")
    page = json.loads(unescape(match[1]))
    if page["component"] not in {"WaasShowJobsPage", "WaasJobListingsPage"}:
        raise ValueError("unexpected YC jobs page")
    rows = []
    for item in page["props"]["jobPostings"]:
        if item.get("type") != "Internship" or item.get("isIncomplete") or not item.get("location"):
            continue
        url = urljoin(YC, item["url"])
        row = listing(
            item["companyName"], item["title"], item["location"], url, f"yc:{item['id']}",
            url, source_label=provenance,
        )
        row["description"] = f"{item.get('prettyRole') or ''} {' '.join(item.get('skills') or [])}"
        if item.get("minSchoolYear"):
            row["school_year_requirement"] = item["minSchoolYear"]
        rows.append(row)
    return rows


def simplify_listings(body, provenance):
    rows = []
    company = ""
    for table_row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", body, re.S | re.I):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", table_row, re.S | re.I)
        if len(cells) != 5:
            continue
        name, title, location, application, age = cells
        name = Page(name).text
        if name != "↳":
            company = re.sub(r"^[^\w]+", "", name).strip()
        if not company or not re.fullmatch(r"(?:[0-9]|[1-8][0-9]|90)d", Page(age).text):
            continue
        links = Page(application).links
        url = next((link for link in links if link.startswith("https://")
                    and urlsplit(link).hostname not in {"simplify.jobs", "www.simplify.jobs"}), None)
        if url:
            rows.append(listing(
                company, Page(title).text, Page(location).text, url,
                f"simplify:{canonical_url(url)}", provenance, source_label="Simplify / Pitt CSC",
            ))
    return rows


def speedyapply_listings(body, provenance):
    rows = []
    company = ""
    for line in body.splitlines():
        if not line.startswith("|"):
            continue
        cells = [part.strip() for part in line.strip("|").split("|")]
        if len(cells) != 6:
            continue
        name, title, location, _, application, age = cells
        if name != "↳":
            company = Page(name).text
        if not company or not re.fullmatch(r"(?:[0-9]|[1-8][0-9]|90)d", age):
            continue
        links = Page(application).links
        url = next((link for link in links if link.startswith("https://")
                    and urlsplit(link).netloc.lower() not in {"speedyapply.com", "www.speedyapply.com"}), None)
        if url and ENTRY.search(title):
            rows.append(listing(
                company, Page(title).text, Page(location).text, url,
                f"speedyapply:{canonical_url(url)}", provenance, source_label="SpeedyApply",
            ))
    return rows


def vansh_listings(body, provenance, today):
    rows = []
    company = ""
    for line in body.splitlines():
        if not line.startswith("|"):
            continue
        cells = [part.strip() for part in line.strip("|").split("|")]
        if len(cells) != 5:
            continue
        name, title, location, application, posted = cells
        if name != "↳":
            company = Page(name).text
        if not company or not ENTRY.search(title) or not re.fullmatch(r"[A-Z][a-z]{2} \d{2}", posted):
            continue
        date = datetime.strptime(f"{today.year} {posted}", "%Y %b %d").date()
        if date > today:
            date = date.replace(year=today.year - 1)
        if date < today - timedelta(days=90):
            continue
        links = Page(application).links
        if links and links[0].startswith("https://"):
            rows.append(listing(
                company, Page(title).text, Page(location).text, links[0],
                f"vansh:{canonical_url(links[0])}", provenance, source_label="Vansh internship tracker",
            ))
    return rows


def hn_listings(now):
    def search(endpoint, **parameters):
        body, _ = fetch(HN_API + endpoint + "?" + urlencode(parameters))
        return json.loads(body)["hits"]

    threads = search("search_by_date", query="Ask HN: Who is hiring?",
                     tags="story,author_whoishiring", hitsPerPage=4)
    thread = next((item for item in threads if item["title"].startswith("Ask HN: Who is hiring?")), None)
    if not thread or datetime.fromisoformat(thread["created_at"]) < now - timedelta(days=45):
        return []
    root = thread["objectID"]
    rows = []
    for query in ("intern", "internship"):
        for item in search("search", query=query, tags=f"comment,story_{root}", hitsPerPage=100,
                           typoTolerance="false"):
            if str(item["parent_id"]) != root or not item.get("comment_text"):
                continue
            header = re.split(r"<p\b|<br\b", item["comment_text"], maxsplit=1, flags=re.I)[0]
            parts = [part.strip() for part in Page(header).text.split("|")]
            if len(parts) < 3 or not ENTRY.search(parts[1]):
                continue
            identity = item["objectID"]
            url = f"https://news.ycombinator.com/item?id={identity}"
            rows.append(listing(parts[0], parts[1], " | ".join(parts[2:]), url, f"hn:{identity}",
                                url, source_label="Hacker News Who is Hiring"))
    return list({row["external_id"]: row for row in rows}.values())


def global500_listings(body, provenance):
    if "Jobs at 500 Global companies" not in body:
        raise ValueError("500 Global job board heading missing")
    rows = []
    for title_html, card in re.findall(r"<h3\b[^>]*>(.*?)</h3>(.*?)(?=<h3\b|$)", body, re.S):
        title = Page(title_html).text
        if not ENTRY.search(title):
            continue
        company = re.match(r"\s*<p\b[^>]*>.*?<a\b[^>]*>(.*?)</a>", card, re.S)
        location = re.search(r'class="[^"]*lucide-map-pin[^"]*"[^>]*>.*?</svg>(.*?)</div>', card, re.S)
        apply = re.search(r'<a\b[^>]*href="(https://[^"]+)"[^>]*aria-label="Apply for ', card)
        if company and location and apply:
            url = canonical_url(unescape(apply[1]))
            row = listing(
                Page(company[1]).text.removesuffix(" (opens in a new tab)"),
                title, Page(location[1]).text, url, f"500global:{url}",
                provenance, source_label="500 Global",
            )
            description = re.search(r"<details\b[^>]*>(.*?)</details>", card, re.S)
            if description:
                row["description"] = Page(description[1]).text
            rows.append(row)
    return rows


def listing_snapshot(feed, conditional, now):
    kind = feed["kind"]
    if kind == "hn":
        return hn_listings(now), {}
    url = feed["url"]
    html_board = kind in {"yc", "500global"}
    if html_board and not page_allowed(url):
        raise ValueError("portfolio job board disallows crawling")
    body, headers = fetch(url, conditional, restrict=html_board)
    if body is None:
        return None, headers
    if kind == "yc":
        rows = yc_listings(body, "YC Work at a Startup")
    elif kind == "500global":
        rows = global500_listings(body, feed["source"])
    elif kind == "simplify":
        rows = simplify_listings(body, feed["source"])
    elif kind == "vansh":
        rows = vansh_listings(body, feed["source"], now.date())
    elif kind == "speedyapply":
        rows = speedyapply_listings(body, feed["source"])
    else:
        raise ValueError(f"unknown listing feed: {kind}")
    return rows, headers
