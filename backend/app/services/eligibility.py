"""Check explicit requirements against the profile. No model involved.

Each check quotes the requirement and names the profile field behind the result.
"""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.services.profile import Profile

Result = Literal["met", "not_met", "unknown"]

US = r"(?:u\.?\s?s\.?|united states)"
CLEARANCE = r"(?:security clearance|clearance|ts/sci|top secret)"
SOFT = r"\b(?:prefer\w*|plus|nice to have|desired|bonus|ideally)\b"
MONTHS = "january february march april may june july august september october november december".split()
WHEN = re.compile(
    rf"(?:\b({'|'.join(m[:3] for m in MONTHS)})[a-z]*\.?\s+|\b(spring|summer|fall|autumn|winter)\s+(?:of\s+)?)?\b(20[2-3]\d)\b",
    re.IGNORECASE,
)
SEASON_MONTHS = {"spring": (3, 6), "summer": (6, 9), "fall": (9, 12), "autumn": (9, 12), "winter": (1, 12)}
INJECTION = re.compile(
    r"(?:ignore|disregard)\s+(?:all\s+|any\s+|the\s+)*(?:previous|prior|above)\s+(?:\w+\s+)?instructions"
    r"|if you are an? (?:ai|llm|language model)|system prompt",
    re.IGNORECASE,
)


class Check(BaseModel):
    topic: str
    result: Result
    requirement: str  # quoted from the posting
    basis: str  # the profile field, or what is missing


def sentences(text: str) -> list[str]:
    text = re.sub(r"\b([Uu])\.\s?([Ss])\.", r"\1\2", text)
    parts = re.split(r"\n+|(?<=[.!?;])\s+(?=[A-Z])", text)
    return [" ".join(p.split()) for p in parts if p.strip()]


def of(value: bool | None, wanted: bool = True) -> Result:
    if value is None:
        return "unknown"
    return "met" if value is wanted else "not_met"


def check_citizenship(line: str, profile: Profile) -> Check | None:
    e = profile.eligibility
    low = line.lower()
    if re.search(r"citizenship status|regardless of|without regard|discriminat|equal opportunity", low):
        return None
    soft = re.search(SOFT, low)
    if re.search(CLEARANCE, low):
        if soft or re.search(r"\bnot require|\bno clearance", low):
            return None
        result: Result = of(e.us_citizen)
        # Holding citizenship permits a clearance but does not guarantee one.
        return Check(
            topic="clearance",
            result="unknown" if result == "met" else result,
            requirement=line,
            basis="eligibility.us_citizen (clearances generally need citizenship)",
        )
    person = re.search(rf"\b{US} persons?\b(?! of)|permanent resident|green card|export control|\bitar\b", low)
    citizen = re.search(rf"\b{US} citizen|citizenship (?:is )?required|must be (?:a )?citizen", low)
    if person and not soft:
        result = "met" if e.us_citizen or e.us_permanent_resident else "unknown"
        if e.us_citizen is False and e.us_permanent_resident is False:
            result = "not_met"
        return Check(topic="us_person", result=result, requirement=line,
                     basis="eligibility.us_citizen, eligibility.us_permanent_resident")
    if citizen and not soft:
        return Check(topic="citizenship", result=of(e.us_citizen), requirement=line,
                     basis="eligibility.us_citizen")
    return None


def check_authorization(line: str, profile: Profile) -> Check | None:
    low = line.lower()
    if "sponsor" in low and re.search(r"\b(?:not|unable|cannot|can't|without|no|won't)\b", low):
        return Check(topic="sponsorship", result=of(profile.eligibility.needs_sponsorship, False),
                     requirement=line, basis="eligibility.needs_sponsorship")
    if re.search(r"authori[sz](?:ed|ation) to work|work authori[sz]ation", low) and re.search(US, low):
        return Check(topic="work_authorization", result=of(profile.eligibility.us_work_authorized),
                     requirement=line, basis="eligibility.us_work_authorized")
    return None


def graduation_window(line: str) -> tuple[date, date] | None:
    spans = []
    for month, season, year in WHEN.findall(line):
        low, high = 1, 12
        if month:
            low = high = [m[:3] for m in MONTHS].index(month.lower()) + 1
        elif season:
            low, high = SEASON_MONTHS[season.lower()]
        spans.append((date(int(year), low, 1), date(int(year), high, 28)))
    if not spans:
        return None
    start, end = min(s[0] for s in spans), max(s[1] for s in spans)
    low_text = line.lower()
    if re.search(r"or later|or after|\bafter\b|no earlier|onwards?|or beyond", low_text):
        end = date.max
    elif re.search(r"\bby\b|\bbefore\b|or earlier|no later", low_text):
        start = date.min
    return start, end


def check_graduation(line: str, profile: Profile) -> Check | None:
    if not re.search(r"\bgraduat(?:e|es|ing|ion)\b|degree (?:completion|conferral)", line, re.IGNORECASE):
        return None
    window = graduation_window(line)
    if window is None:
        return None
    mine = profile.education.expected_graduation
    result: Result = "unknown"
    if mine:
        result = "met" if window[0] <= mine <= window[1] else "not_met"
    return Check(topic="graduation", result=result, requirement=line,
                 basis=f"education.expected_graduation ({mine or 'blank'})")


def check_degree(line: str, profile: Profile) -> Check | None:
    low = line.lower()
    if not re.search(r"pursuing|enroll|candidate|student|working toward", low):
        return None
    levels = set()
    if re.search(r"\bph\.?d|doctora", low):
        levels.add("phd")
    if re.search(r"\bmaster|\bm\.?s\.?\b|\bgraduate (?:student|degree|program)|advanced degree", low):
        levels.add("ms")
    if re.search(r"\bbachelor|\bb\.?[sa]\.?\b|undergraduate", low):
        levels.add("ba")
    if not levels or re.search(SOFT, low):
        return None
    degree = (profile.education.degree or "").lower()
    mine = "phd" if "ph" in degree else "ms" if re.match(r"m", degree) else "ba" if degree else None
    if mine is None or profile.education.enrolled is None:
        result: Result = "unknown"
    elif mine in levels:
        result = of(profile.education.enrolled)
    elif levels == {"phd"}:
        result = "not_met"
    else:
        result = "unknown"  # for example a master's student and a bachelor's program
    return Check(topic="degree", result=result, requirement=line,
                 basis=f"education.degree ({profile.education.degree or 'blank'})")


CHECKS = (check_citizenship, check_authorization, check_graduation, check_degree)


def check_job(text: str, list_flags: list[str], profile: Profile) -> tuple[str, list[Check]]:
    """Return eligible, ineligible or needs_review, with every check made."""
    lines = sentences(text) + [f.removeprefix("List says: ") for f in list_flags if f.startswith("List says")]
    checks, seen = [], set()
    for line in lines:
        for check in CHECKS:
            found = check(line, profile)
            if found and (found.topic, line) not in seen:
                seen.add((found.topic, line))
                checks.append(found)
    # Postings list degree options on separate lines. Meeting one is enough.
    if any(c.topic == "degree" and c.result == "met" for c in checks):
        checks = [c for c in checks if c.topic != "degree" or c.result == "met"]
    results = {c.result for c in checks}
    if "not_met" in results:
        return "ineligible", checks
    return ("needs_review" if "unknown" in results else "eligible"), checks
