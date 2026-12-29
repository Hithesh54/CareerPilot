import httpx

from app.connectors.base import Posting, escaped_html_to_text, get_json, parse_time

# Some boards put only the work arrangement in location.name.
ARRANGEMENTS = {"hybrid", "in-office", "in office", "onsite", "on-site", "distributed", "remote", ""}


def parse(item: dict) -> Posting:
    location = ((item.get("location") or {}).get("name") or "").strip()
    if location.lower() in ARRANGEMENTS:
        offices = [o.get("location") or o.get("name") for o in item.get("offices") or []]
        location = "; ".join(dict.fromkeys(p for p in [location, *offices] if p))
    return Posting(
        external_id=str(item["id"]),
        requisition_id=item.get("requisition_id") or None,
        title=item["title"].strip(),
        location=location,
        description=escaped_html_to_text(item.get("content")),
        job_url=item["absolute_url"],
        apply_url=item["absolute_url"],
        source_updated_at=parse_time(item.get("updated_at")),
        teams=[d["name"] for d in item.get("departments") or [] if d.get("name")],
        raw=item,
    )


async def fetch(client: httpx.AsyncClient, board: str) -> list[Posting]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
    data = await get_json(client, url, {"content": "true"})
    return [parse(item) for item in data["jobs"]]
