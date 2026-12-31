"""Local dashboard API.

Run from backend/: uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.routes import router

HEADER = "x-careerpilot"

# No CORS and no public docs: only the local Next.js server should call this.
app = FastAPI(title="CareerPilot", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def only_the_dashboard(request: Request, call_next):
    """A web page cannot send this header to another origin without permission,
    and this API never grants it. That stops other sites from changing records."""
    if request.method not in ("GET", "HEAD") and request.headers.get(HEADER) != "1":
        return JSONResponse({"detail": "Changes must come from the dashboard"}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# Added last, so it runs first. It stops a hostile domain that points at 127.0.0.1.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.include_router(router)
