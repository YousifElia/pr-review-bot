"""Take the presentation screenshots (docs/SCREENSHOTS.md) the same way every time.

Needs Playwright, which drives the Chrome already on this laptop (no browser download):

    .venv\\Scripts\\python -m pip install playwright

Then, with Ollama and the chat page running (python -m prbot chat):

    .venv\\Scripts\\python scripts\\take_screenshots.py           # all of them
    .venv\\Scripts\\python scripts\\take_screenshots.py github    # GitHub pages only (no model needed)
    .venv\\Scripts\\python scripts\\take_screenshots.py chat      # the chat page only
    .venv\\Scripts\\python scripts\\take_screenshots.py examples  # more GitHub pictures, not in the deck

Pictures go to docs/screenshots/ (the extra ones to docs/screenshots/examples/) at twice the screen resolution. GitHub pages are opened
signed out (the demo repo is public), so nothing private can show. Chat answers come from the
model and change a little from run to run: look at every picture before it goes on a slide.

The chat part changes the local database (data/prbot.sqlite) twice: it moves the last chat
visit back to Wed 08:50, just before away run 2, so the page has something to catch up on; and
it asks for a fix of an eval PR, then deletes that proposal and its activity-log line, so nobody
can apply it and later catch-ups don't report it.
"""

from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

from playwright.sync_api import Locator, Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from prbot.config import DB_PATH  # noqa: E402
from prbot.store import Store, utc_now  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
REPO_URL = "https://github.com/YousifElia/requests-review-demo"
CHAT_URL = "http://127.0.0.1:7860/"
AWAY_SINCE = "2026-12-02T13:50:00+00:00"  # Wed 08:50 local time, five minutes before away run 2
FIX_PR = 8  # an eval PR: its fix is proposed for the picture and never applied

# Stretch the chat box to fit its messages, so one picture holds a whole exchange.
TALL_CHAT = """
.block:has(> .wrapper > .bubble-wrap), .wrapper:has(> .bubble-wrap), .bubble-wrap {
    height: auto !important; max-height: none !important; overflow: visible !important; }
"""


def save(page: Page, name: str, box: dict) -> None:
    path = OUT / f"{name}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=path, clip=box, full_page=True)
    print(f"saved {path.relative_to(ROOT)} ({box['width']:.0f} x {box['height']:.0f} px, shown at 2x)")


def around(*elements: Locator, pad: int = 12) -> dict:
    """The smallest box holding all the elements, plus a margin. Pages open in a window tall enough
    that nothing scrolls, so these are page coordinates."""
    boxes = [e.bounding_box() for e in elements]
    left = max(min(b["x"] for b in boxes) - pad, 0)
    top = max(min(b["y"] for b in boxes) - pad, 0)
    right = max(b["x"] + b["width"] for b in boxes) + pad
    bottom = max(b["y"] + b["height"] for b in boxes) + pad
    return {"x": left, "y": top, "width": right - left, "height": bottom - top}


# GitHub --------------------------------------------------------------------------------------

def github_shots(browser) -> None:
    page = browser.new_page(viewport={"width": 1280, "height": 2400}, device_scale_factor=2)

    def open_page(path: str) -> None:
        page.goto(f"{REPO_URL}{path}", wait_until="load")  # GitHub never goes network-idle
        page.wait_for_timeout(2500)  # some parts fill in after the load event

    def bot_reviews() -> Locator:
        return page.locator(".js-timeline-item", has=page.locator('[id^="pullrequestreview-"]'))

    # Away mode: the bot's review of PR #10, with its inline comment on the exact line.
    open_page("/pull/10")
    save(page, "github_pr10_review", around(bot_reviews().first))

    # The same comment in the "Files changed" tab, right under the line it is about.
    open_page("/pull/10/files")
    save(page, "github_pr10_files", around(page.locator("div.file").first))

    # The fix loop as GitHub shows it: first review, the commit made by typing apply, second review.
    open_page("/pull/5")
    save(page, "github_pr5_fix_loop", around(bot_reviews().first, bot_reviews().last))
    # The end of that loop, big enough to read on a slide: the commit made by typing apply, then the re-review.
    commit = page.locator(".js-timeline-item", has_text="Fix review findings").last
    save(page, "github_pr5_after_apply", around(commit, bot_reviews().last))
    page.close()


def example_shots(browser) -> None:
    """More GitHub pictures for the team, kept apart so the deck's pictures stay as they are."""
    page = browser.new_page(viewport={"width": 1280, "height": 2400}, device_scale_factor=2)

    def review_of(pr: int, name: str) -> None:
        page.goto(f"{REPO_URL}/pull/{pr}", wait_until="load")
        page.wait_for_timeout(2500)
        review = page.locator(".js-timeline-item", has=page.locator('[id^="pullrequestreview-"]')).first
        save(page, f"examples/{name}", around(review))

    review_of(1, "github_pr1_security_caught")    # credentials kept on redirects to another host: caught
    review_of(6, "github_pr6_cve_missed")          # a real CVE fix undone: the bot repeats the PR's claim
    review_of(8, "github_pr8_suggested_fix")       # a one-click "suggested change" on the right line
    review_of(11, "github_pr11_clean_no_problems")  # a clean PR left alone
    page.close()


# Chat page -----------------------------------------------------------------------------------

def busy(page: Page) -> bool:
    """True while Gradio is still working on a request: its status trackers drop the `hide` class
    (and show "generating") from the moment a question is sent until the last answer is in."""
    return page.evaluate("""() => {
        if (document.querySelector('.progress-text')) return true;
        const trackers = [...document.querySelectorAll('[data-testid="status-tracker"]')];
        if (trackers.some(t => !t.classList.contains('hide'))) return true;
        const rows = document.querySelectorAll('.message-row');
        return !rows.length || !rows[rows.length - 1].classList.contains('bot-row');
    }""")


def wait_for_answer(page: Page, timeout_s: int = 300) -> None:
    page.wait_for_timeout(1500)  # let the request start
    deadline = time.monotonic() + timeout_s
    calm_since, last_text = None, None
    while time.monotonic() < deadline:
        text = page.locator(".bubble-wrap").inner_text() if page.locator(".bubble-wrap").count() else ""
        if busy(page) or text != last_text:
            calm_since, last_text = None, text
        elif calm_since is None:
            calm_since = time.monotonic()
        elif time.monotonic() - calm_since > 3:
            return
        page.wait_for_timeout(500)
    raise TimeoutError("the chat page was still answering after 5 minutes")


def ask(page: Page, question: str) -> None:
    box = page.locator("textarea").first
    box.fill(question)
    box.press("Enter")
    wait_for_answer(page)


def last_exchange(page: Page) -> dict:
    """From the last question to the bottom of the chat."""
    question = page.locator('.message-row:not(.bot-row)').last
    chat = page.locator(".bubble-wrap")
    q, c = question.bounding_box(), chat.bounding_box()
    top = q["y"] - 12
    return {"x": c["x"], "y": top, "width": c["width"], "height": c["y"] + c["height"] - top + 8}


def chat_shots(browser) -> None:
    store = Store(DB_PATH)
    store.set_state("last_chat_visit", AWAY_SINCE)
    page = browser.new_page(viewport={"width": 900, "height": 2400}, device_scale_factor=2)
    page.goto(CHAT_URL, wait_until="load")
    wait_for_answer(page)
    page.add_style_tag(content=TALL_CHAT)
    page.wait_for_timeout(500)
    header = page.locator('[data-testid="markdown"]').first
    chat = page.locator(".block", has=page.locator(".bubble-wrap")).last
    save(page, "chat_1_welcome_back", around(header, chat))

    ask(page, "Explain the problem you found in PR #10.")
    save(page, "chat_2_follow_up", last_exchange(page))

    ask(page, "Where is the Authorization header removed on redirects?")
    save(page, "chat_3_search_code", last_exchange(page))

    started = utc_now()
    ask(page, f"Fix PR #{FIX_PR}.")
    # Open the step to show the diff. Its title comes first in the answer's row; the answer itself may
    # repeat the words ("Proposed fix for PR #8 ..."), and clicking that does nothing.
    page.locator(".message-row.bot-row").last.get_by_text(f"Proposed fix for PR #{FIX_PR}").first.click()
    page.wait_for_timeout(800)
    save(page, "chat_4_fix_proposal", last_exchange(page))
    page.close()
    # This proposal exists only for the picture, and PR #8 is in the eval set: drop it, and its line in
    # the activity log, so no one can apply it and the next catch-up doesn't report it.
    store.delete_state(f"proposed_fix:{FIX_PR}")
    with sqlite3.connect(DB_PATH) as db:
        db.execute("DELETE FROM events WHERE kind = 'fix_proposed' AND pr = ? AND at >= ?", (FIX_PR, started))


def main(groups: list[str]) -> None:
    groups = groups or ["github", "chat"]
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        if "github" in groups:
            github_shots(browser)
        if "examples" in groups:
            example_shots(browser)
        if "chat" in groups:
            chat_shots(browser)
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1:])
