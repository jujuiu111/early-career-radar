"""Candidate rules and persistent opportunity identity."""

from difflib import SequenceMatcher
import calendar
import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4


ENTRY = re.compile(
    r"\bintern(?:ship)?s?\b|\b(?:research assistant|student researcher|apprentice|"
    r"undergraduate fellow|founder.s associate)\b|インターン", re.I
)
TECH = re.compile(
    r"\b(?:product|data|analytics|machine learning|ai|research|robotics|software|"
    r"strategy|economics|automation|engineering|technical)\b|データ|機械学習|プロダクト", re.I
)
GRAD_ONLY_TITLE = re.compile(r"\b(?:ph\.?d\.?|doctoral|mba|postdoc)\b", re.I)
GRAD = re.compile(
    r"\b(?:expected\s+)?graduat(?:ion|es?|ing)(?:\s+date)?\s+"
    r"(?:(?:must be|should be|is|in|between|from|by|of|on|no later than|no earlier than|after|before)\s+)?"
    r"(?:[A-Z][a-z]+\s+)?20\d{2}"
    r"(?:(?:\s*(?:–|—|-|to|through|and|or|,)\s*)(?:[A-Z][a-z]+\s+)?20\d{2})*",
    re.I,
)
CLASS = re.compile(r"\bclass(?:es)? of 20\d{2}(?:\s*(?:,|and|or|/|–|-)\s*20\d{2})*", re.I)
EXCLUDED = re.compile(
    r"\b(?:phd|doctoral|graduate|master.s)\s+(?:students?|candidates?)\s+only\b|"
    r"\b(?:only|exclusively)\s+(?:open to\s+)?(?:phd|doctoral|graduate|master.s|penultimate.year)\b|"
    r"\b(?:must be (?:a |an )?|currently pursuing (?:a |an )?)(?:phd|doctoral|master.s|graduate degree)\b|"
    r"\b(?:minimum(?: of)?|at least)\s+[3-9]\+?\s+years? of (?:professional|full.time|work) experience",
    re.I,
)
YOUNGER = re.compile(
    r"\b(?:freshm[ae]n|sophomores?|first.year\s+(?:college|undergraduate|university)\s+students?|"
    r"second.year\s+(?:college|undergraduate|university)\s+students?|"
    r"all undergraduate (?:years|class years))\b", re.I
)
UNDERGRAD = re.compile(r"\b(?:undergraduates?|bachelor.s (?:degree|program)|baccalaureate)\b", re.I)
CITIZENSHIP = re.compile(r"\b(?:U\.?S\.? citizens?|permanent residents?)\b", re.I)
TRACKING = {"source", "ref", "referrer", "gh_src", "fbclid", "gclid", "lever-source", "ashby_jid"}
ELIGIBILITY_POINTS = {"Confirmed eligible": 25, "Likely eligible": 18, "Eligibility unclear": 8, "Ineligible": 0}


def canonical_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username:
        raise ValueError("expected HTTPS application link")
    host = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    if host in {"jobs.ashbyhq.com", "jobs.lever.co"}:
        path = path.removesuffix("/application").removesuffix("/apply")
        parts = path.split("/")
        if len(parts) == 3:
            path = f"/{parts[1].lower()}/{parts[2]}"
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in TRACKING
             and not (host == "jobs.ashbyhq.com" and key.lower() == "embed")]
    return urlunsplit(("https", host, path, urlencode(sorted(query)), ""))


def normalized(value):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def title_key(title):
    return " ".join(re.sub(r"\binternship\b", "intern", normalized(title)).split())


def location_key(location):
    value = re.sub(r"\b(?:ca|california|us|usa|hybrid|onsite|on site)\b", "", normalized(location))
    value = " ".join(value.split())
    return "san francisco" if value in {"sf", "san francisco bay area"} else value


def listing_title_key(row):
    title = title_key(row["title"])
    city = location_key(row["location"])
    return title.removesuffix(f" {city}") if city else title


def unordered_title(title):
    title = re.sub(r"\b(?:fall|winter|spring|summer) 20\d{2}\b", "", title)
    title = re.sub(r"\bengineering\b", "engineer", title)
    return sorted(title.split())


def eligibility(text, year):
    restrictive = EXCLUDED.search(text)
    grad = list(GRAD.finditer(text)) + list(CLASS.finditer(text))
    has_matching_year = False
    for match in grad:
        dates = re.findall(r"(?:(\b[A-Za-z]+)\s+)?(20\d{2})", match.group())
        months = {name.lower(): index for index in range(1, 13)
                  for name in (calendar.month_name[index], calendar.month_abbr[index])}
        bounds = [(int(number), months.get(month.lower())) for month, number in dates]
        years = [number for number, _ in bounds]
        candidate = (year, 5)
        clause = match.group().lower()
        if "before " in clause:
            accepted = candidate < (years[0], bounds[0][1] or 1)
        elif "after " in clause:
            accepted = candidate > (years[0], bounds[0][1] or 12)
        elif "no later than" in clause or " by " in clause:
            accepted = candidate <= (years[-1], bounds[-1][1] or 12)
        elif "no earlier than" in clause:
            accepted = candidate >= (years[0], bounds[0][1] or 1)
        elif len(years) > 1 and re.search(r"between|through|\bto\b|[–—-]", clause):
            accepted = (years[0], bounds[0][1] or 1) <= candidate <= (years[-1], bounds[-1][1] or 12)
        else:
            accepted = any(number == year and month in (None, 5) for number, month in bounds)
        if not accepted:
            return "Ineligible", match.group()
        has_matching_year = True
    if restrictive:
        return "Ineligible", restrictive.group()
    citizenship = CITIZENSHIP.search(text)
    if citizenship:
        start = max(0, citizenship.start() - 32)
        return "Eligibility unclear", text[start:citizenship.end() + 100].strip()
    if has_matching_year:
        return "Confirmed eligible", grad[0].group()
    younger = YOUNGER.search(text)
    if younger and not re.search(r"\b(?:not open to|except|excluding|no)\s*$", text[:younger.start()], re.I):
        return "Confirmed eligible", younger.group()
    undergrad = UNDERGRAD.search(text)
    if undergrad:
        return "Likely eligible", undergrad.group()
    return "Eligibility unclear", ""


def prepare(row, year, today):
    text = row["description"]
    title = row["title"]
    if row["category"] == "Jobs":
        if not ENTRY.search(title) or not TECH.search(f"{title} {text}"):
            return None
        if re.search(r"\b(?:intern(?:ship)?|co op) (?:program )?(?:manager|coordinator)\b", title, re.I):
            return None
    result = {key: value for key, value in row.items() if key != "description"}
    result["url"] = canonical_url(row["url"])
    cycle = re.search(r"\b(?:spring|summer|fall|winter)\s*[-,]?\s*20\d{2}\b", title, re.I)
    title_year = re.search(r"\b20\d{2}\b", title)
    result["cycle"] = row["cycle"] or (cycle.group().title() if cycle else title_year.group() if title_year else "")
    if result["cycle"] and int(re.search(r"20\d{2}", result["cycle"]).group()) < today.year:
        result["status"] = "closed"
    degree = GRAD_ONLY_TITLE.search(title) if row["category"] == "Jobs" else None
    if degree:
        result["eligibility"], result["evidence"] = "Ineligible", title
    else:
        result["eligibility"], result["evidence"] = eligibility(f"{title}. {text}", year)
    result["content_hash"] = hashlib.sha256(normalized(text).encode()).hexdigest() if text else ""
    result["score_breakdown"] = {
        "role": 25 if TECH.search(title) else 16,
        "eligibility": ELIGIBILITY_POINTS[result["eligibility"]],
        "technical learning": 15 if TECH.search(text) else 0,
        "location": 5 if re.search(r"san francisco|berkeley|new york|tokyo|remote|bay area|foster city",
                                   row["location"], re.I) else 0,
    }
    result["score"] = sum(result["score_breakdown"].values())
    return result


def merge(records, row, source, timestamp, current_ids):
    """Keep stable IDs and preserve an official URL when an alias is encountered."""
    candidates = []
    for key, record in records.items():
        aliases = record["aliases"]
        for revision in aliases.values():
            if row["external_id"] == revision["external_id"]:
                candidates.append((3, key))
                break
            if row["cycle"] != revision["cycle"] and row["cycle"] and revision["cycle"]:
                continue
            if row["url"] == revision["url"]:
                candidates.append((3, key))
                break
            if revision["external_id"] in current_ids and revision["source"] == source:
                continue
            if normalized(row["company"]) != normalized(revision["company"]):
                continue
            left, right = location_key(row["location"]), location_key(revision["location"])
            if left and right and left != right:
                continue
            same_content = row["content_hash"] and row["content_hash"] == revision["content_hash"]
            left_title, right_title = listing_title_key(row), listing_title_key(revision)
            same_platform_title = (
                revision["source"] != source and not (row["official"] and revision["official"])
                and unordered_title(left_title) == unordered_title(right_title)
            )
            if left_title == right_title or same_platform_title or (
                same_content and SequenceMatcher(None, left_title, right_title).ratio() >= 0.85
            ):
                candidates.append((2 if same_content else 1, key))
                break
    rank = max((score for score, _ in candidates), default=0)
    best = {key for score, key in candidates if score == rank}
    key = best.pop() if len(best) == 1 else uuid4().hex
    record = records.setdefault(key, {"first_seen": timestamp, "aliases": {}})
    record["aliases"][row["external_id"]] = {**row, "source": source}
    return key
