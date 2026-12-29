import httpx

from app.connectors.base import FeedError, Posting, get_json, html_to_text

PAGE_SIZE = 100
MAX_PAGES = 100


def parse(item: dict) -> Posting:
    categories = item.get("categories") or {}
    locations = categories.get("allLocations") or [categories.get("location")]
    # descriptionPlain leaves out the requirement lists and closing text.
    sections = [item.get("descriptionPlain") or ""]
    for block in item.get("lists") or []:
        sections.append(f"{block.get('text', '')}\n{html_to_text(block.get('content'))}")
    sections.append(item.get("additionalPlain") or "")
    salary = item.get("salaryRange") or {}
    pay = None
    if salary.get("min") is not None and salary.get("max") is not None:
        pay = f"{salary['min']}-{salary['max']} {salary.get('currency', '')} {salary.get('interval', '')}".strip()
    return Posting(
        external_id=item["id"],
        title=item["text"].strip(),
        location="; ".join(loc for loc in locations if loc),
        description="\n\n".join(s.strip() for s in sections if s.strip()),
        job_url=item["hostedUrl"],
        apply_url=item["applyUrl"],
        compensation=pay,
        teams=[t for t in (categories.get("department"), categories.get("team")) if t],
        is_remote=item.get("workplaceType") == "remote",
        is_internship=(categories.get("commitment") or "").lower().startswith("intern"),
        raw=item,
    )


async def fetch(client: httpx.AsyncClient, board: str) -> list[Posting]:
    url = f"https://api.lever.co/v0/postings/{board}"
    found: dict[str, Posting] = {}
    for page in range(MAX_PAGES):
        params = {"mode": "json", "limit": PAGE_SIZE, "skip": page * PAGE_SIZE}
        items = await get_json(client, url, params)
        found.update((item["id"], parse(item)) for item in items)
        if len(items) < PAGE_SIZE:
            return list(found.values())
    raise FeedError(f"more than {MAX_PAGES} pages")
