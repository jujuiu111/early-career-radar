"""Fetch only configured sources and discover boards linked from startup websites."""

from datetime import datetime
from html.parser import HTMLParser
import ipaddress
import json
import re
import socket
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser


AGENT = "EarlyCareerRadar/1.0"
ATS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}
BOARD_HOSTS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
}
DATE = r"[A-Z][a-z]+ \d{1,2}, 20\d{2}"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, conditional=None, restrict=False):
    if restrict:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.port not in (None, 443)
            or any(not ipaddress.ip_address(entry[4][0]).is_global
                   for entry in socket.getaddrinfo(parsed.hostname, 443))
        ):
            raise ValueError("expected public HTTPS website")
    request = Request(url, headers={"User-Agent": AGENT, **(conditional or {})})
    try:
        with build_opener(*([NoRedirect()] if restrict else [])).open(request, timeout=6) as response:
            body = response.read(12_000_001)
            if len(body) > 12_000_000:
                raise ValueError("response exceeds limit")
            headers = {
                target: response.headers[source]
                for source, target in [("ETag", "If-None-Match"), ("Last-Modified", "If-Modified-Since")]
                if response.headers.get(source)
            }
            return body.decode("utf-8", errors="replace"), headers
    except HTTPError as error:
        if error.code == 304:
            return None, conditional
        raise


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.links = []
        self.skip = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.skip = tag
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag == self.skip:
            self.skip = None

    def handle_data(self, data):
        if self.skip is None:
            self.parts.append(data)

    @property
    def text(self):
        return " ".join(" ".join(self.parts).split())


def page_allowed(url):
    robots = RobotFileParser()
    try:
        body, _ = fetch(urljoin(url, "/robots.txt"), restrict=True)
    except HTTPError as error:
        if error.code == 404:
            return True
        raise
    robots.parse(body.splitlines())
    return robots.can_fetch(AGENT, url) and not robots.crawl_delay(AGENT)


def discover_board(company):
    url = company["website"]
    if not page_allowed(url):
        return None
    body, _ = fetch(url, restrict=True)
    links = [urljoin(url, link) for link in Page(body).links]
    careers = next(
        (link for link in links if urlsplit(link).netloc == urlsplit(url).netloc
         and re.search(r"/(?:careers|jobs)/?$", urlsplit(link).path)), None
    )
    for link in links:
        board = linked_board(link, company["company"])
        if board:
            return board
    if careers and careers != url and page_allowed(careers):
        body, _ = fetch(careers, restrict=True)
        for link in Page(body).links:
            board = linked_board(urljoin(careers, link), company["company"])
            if board:
                return board
    return None


def linked_board(url, company):
    parsed = urlsplit(url)
    slug = parsed.path.strip("/").split("/")[0]
    kind = BOARD_HOSTS.get(parsed.netloc.lower())
    if kind and re.fullmatch(r"[a-zA-Z0-9_-]+", slug):
        return {"kind": kind, "slug": slug, "company": company}


def board_id(source):
    return f"{source['kind']}:{source['slug'].lower()}"


def board_snapshot(source, conditional=None):
    kind = source["kind"]
    body, headers = fetch(ATS[kind].format(source["slug"]), conditional)
    if body is None:
        return None, headers
    payload = json.loads(body)
    rows = payload if kind == "lever" else payload["jobs"]
    if not isinstance(rows, list):
        raise ValueError("expected a list of postings")
    records = []
    for item in rows:
        if kind == "greenhouse":
            title, url = item["title"], item["absolute_url"]
            location = item["location"]["name"]
            description = Page(Page(item.get("content") or "").text).text
            posted = item.get("first_published")
            identity = item["id"]
        elif kind == "lever":
            title, url = item["text"], item["hostedUrl"]
            location = item["categories"].get("location")
            description = " ".join([item.get("descriptionPlain") or ""] + [
                Page(section.get("content") or "").text for section in item.get("lists", [])
            ])
            posted = None
            identity = item["id"]
        else:
            if item.get("isListed") is False:
                continue
            title, url = item["title"], item["jobUrl"]
            location = item.get("location")
            description = item.get("descriptionPlain") or ""
            posted = item.get("publishedAt")
            identity = item.get("id") or urlsplit(url).path
        records.append(dict(
            title=title, url=url, location=location or "", description=description,
            posted=posted, external_id=f"{board_id(source)}:{identity}", official=True,
            company=source["company"], category="Jobs", status="open", cycle="",
        ))
    return records, headers


def parse_day(value):
    return datetime.strptime(value, "%B %d, %Y").date()


def program_snapshot(source, today):
    url = source["url"]
    if not page_allowed(url):
        raise ValueError("program page disallows this crawler")
    body, _ = fetch(url, restrict=True)
    page = Page(body).text
    if source["kind"] == "urap":
        match = re.search(
            rf"The ((?:Spring|Fall) 20\d{{2}}) application opens on ({DATE})\."
            rf"\s+The deadline to apply is (?:\w+day, )?([A-Z][a-z]+ \d{{1,2}})"
            rf"(?:st|nd|rd|th)?(?:, (20\d{{2}}))?", page,
        )
        if not match:
            raise ValueError("URAP cycle announcement changed")
        cycle, opening, deadline_day, deadline_year = match.groups()
        deadline = f"{deadline_day}, {deadline_year or cycle.split()[-1]}"
        starts = parse_day(opening)
        undergrad = re.search(r"provides an opportunity for Berkeley undergraduates[^.]*\.", page)
        description = undergrad.group() if undergrad else ""
    else:
        match = re.search(
            rf"now open for (?:for )?applications for the ((?:Summer|Fall|Spring) 20\d{{2}}) Term\."
            rf"\s+Applications are due ({DATE})", page,
        )
        if not match:
            raise ValueError("SULI open cycle announcement changed")
        cycle, deadline = match.groups()
        eligibility_url = source["eligibility_url"]
        if not page_allowed(eligibility_url):
            raise ValueError("SULI eligibility page disallows this crawler")
        requirements, _ = fetch(eligibility_url, restrict=True)
        description = Page(requirements).text
        starts = today
    closes = parse_day(deadline)
    return dict(
        company=source["company"], title=source["title"], url=url, location=source["location"],
        category="Undergraduate research & early career", cycle=cycle, description=description,
        official=True, external_id=f"{source['kind']}:{cycle}", posted=None,
        status="closed" if today > closes else "upcoming" if today < starts else "open",
        deadline=closes.isoformat(), verification=match.group(), eligibility_source=source.get("eligibility_url", url),
    )


def directory_snapshot(url, conditional):
    body, headers = fetch(url, conditional)
    if body is None:
        return [], headers
    return [{
        "company": entry["name"], "website": entry["website"], "source": entry["url"],
        "batch": entry["batch"], "size": entry.get("team_size"), "industry": entry.get("industry"),
        "description": entry.get("one_liner"), "location": entry.get("all_locations"),
        "hiring_signal": entry.get("isHiring"),
    } for entry in json.loads(body)
        if (entry.get("website") or "").startswith("https://") and entry.get("status") == "Active"], headers
