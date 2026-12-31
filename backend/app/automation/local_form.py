"""Practise form filling against a form on this Mac, with made-up data only.

There is deliberately no way to point this at a real employer. The address must
belong to the form started here, and the job must be a local test job.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models import Application, Job, SubmissionAttempt

TEST_SOURCE = "local_test"

PAGE = """<!doctype html><title>Test application</title>
<form id="application">
  <label>Name <input name="name" required></label>
  <label>Email <input name="email" type="email" required></label>
  <label>Resume <input name="resume" type="file" accept=".pdf" required></label>
  <label>Are you available all summer? <input name="availability" EXTRA></label>
  <button>Submit</button>
</form>
<p id="receipt" hidden></p>
<script>
document.querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const reply = await fetch("/submit", { method: "POST", body: new FormData(event.target) });
  const receipt = document.querySelector("#receipt");
  receipt.textContent = (await reply.json()).receipt;
  receipt.hidden = false;
});
</script>"""


class Blocked(Exception):
    """The submission was refused before anything was sent."""


class LocalForm:
    """A form on a free port. Set silent to accept a submission without ever replying."""

    def __init__(self, silent: bool = False, extra_required: bool = False):
        self.received = 0
        self.release = threading.Event()
        form = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, body: bytes, kind: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                page = PAGE.replace("EXTRA", "required" if extra_required else "")
                self.reply(page.encode(), "text/html; charset=utf-8")

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                form.received += 1
                if silent:
                    form.release.wait(30)
                    return
                self.reply(json.dumps({"receipt": f"TEST-{form.received:04}"}).encode(), "application/json")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


def origin(url: str) -> tuple[str, str | None, int | None]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port


def start_attempt(session: Session, application_id: int, url: str) -> int:
    application = session.get(Application, application_id, with_for_update=True)
    if application is None or session.get_one(Job, application.job_id).source != TEST_SOURCE:
        raise Blocked("Only a local test job can be submitted automatically")
    live = session.scalars(
        select(SubmissionAttempt).where(
            SubmissionAttempt.application_id == application_id, SubmissionAttempt.status != "failed"
        )
    ).first()
    if live:
        raise Blocked("This application was already sent. Check the portal before trying again")
    if application.status != "reviewed":
        raise Blocked("Review the application first")
    attempt = SubmissionAttempt(application_id=application_id, destination=url)
    session.add(attempt)
    session.flush()
    return attempt.id


def fill_and_send(url: str, answers: dict[str, str], resume: Path, timeout: float) -> tuple[str, str | None]:
    """Return the attempt status with a receipt or an error."""
    clicked = False
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            page.set_default_timeout(timeout * 1000)
            page.route(
                "**/*",
                lambda route: route.continue_() if origin(route.request.url) == origin(url) else route.abort(),
            )
            page.goto(url)
            for name, value in answers.items():
                page.locator(f'[name="{name}"]').fill(value)
            page.locator('[name="resume"]').set_input_files(resume)
            missing = page.eval_on_selector_all("input:invalid", "inputs => inputs.map(i => i.name)")
            if missing:
                return "failed", f"Needs your answer: {', '.join(missing)}"
            clicked = True
            page.get_by_role("button", name="Submit").click()
            receipt = page.locator("#receipt")
            receipt.wait_for(state="visible")
            return "confirmed", receipt.inner_text()
    except BrowserError as exc:
        # After the click it may have arrived, so it is never sent again automatically.
        reason = str(exc).splitlines()[0][:300]
        return ("confirmation_pending" if clicked else "failed"), reason


def submit(
    sessions: sessionmaker[Session],
    application_id: int,
    form: LocalForm,
    answers: dict[str, str],
    resume: Path,
    url: str | None = None,
    timeout: float = 10,
) -> str:
    url = url or form.url
    if origin(url) != origin(form.url):
        raise Blocked("Automatic submission works only with the local test form")
    try:
        with sessions.begin() as session:
            attempt_id = start_attempt(session, application_id, url)
    except IntegrityError:
        raise Blocked("This application is already being sent") from None

    status, detail = fill_and_send(url, answers, resume, timeout)

    with sessions.begin() as session:
        attempt = session.get_one(SubmissionAttempt, attempt_id)
        application = session.get_one(Application, application_id)
        attempt.status, attempt.finished_at = status, func.now()
        if status == "confirmed":
            attempt.receipt = application.confirmation = detail
            application.status, application.submitted_at = "submitted", func.now()
        else:
            attempt.error = detail
            if status == "confirmation_pending":
                application.status = "confirmation_pending"
    return status
