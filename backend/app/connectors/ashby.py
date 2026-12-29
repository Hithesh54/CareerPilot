import httpx

from app.connectors.base import Posting, get_json, html_to_text


def parse(item: dict) -> Posting:
    others = [s.get("location") for s in item.get("secondaryLocations") or []]
    pay = item.get("compensation") or {}
    return Posting(
        external_id=item.get("id") or item["jobUrl"],
        title=item["title"].strip(),
        location="; ".join(loc for loc in [item.get("location"), *others] if loc),
        description=item.get("descriptionPlain") or html_to_text(item.get("descriptionHtml")),
        job_url=item["jobUrl"],
        apply_url=item.get("applyUrl") or item["jobUrl"],
        compensation=pay.get("compensationTierSummary"),
        teams=list(dict.fromkeys(t for t in (item.get("department"), item.get("team")) if t)),
        is_remote=bool(item.get("isRemote")),
        is_internship=item.get("employmentType") == "Intern",
        raw=item,
    )


async def fetch(client: httpx.AsyncClient, board: str) -> list[Posting]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
    data = await get_json(client, url, {"includeCompensation": "true"})
    return [parse(item) for item in data["jobs"] if item.get("isListed", True)]
