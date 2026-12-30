#!/usr/bin/env python3
"""Retakes the README's screenshots, using the demo's made-up torrents.

    python -m pip install playwright
    python -m playwright install chromium
    python docs/screenshots.py
"""
import os
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import demo  # noqa: E402
from qbthistory import server  # noqa: E402


def take(page, site, folder):
    def save(name):
        page.wait_for_timeout(400)
        page.screenshot(path=folder / name)
        print(f"Saved {folder / name}")

    page.goto(site)
    page.wait_for_selector("#tb tr")
    save("live.png")

    with page.expect_response("**/api/history?range=30d"):
        page.click('#ranges >> text="30 days"')
    save("history.png")

    page.goto(f"{site}/insights")
    page.wait_for_selector("#mb tr")
    page.click("#theme")
    page.mouse.move(0, 0)
    save("insights-dark.png")


def main():
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        path = Path(temp) / "demo.db"
        print("Making up some torrents...")
        live, _ = demo.build(path)
        web = server.Server(("127.0.0.1", 0), None)
        web.RequestHandlerClass = server.make_handler(path, web.server_port, live)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.environ.get("CHROME") or None)
                page = browser.new_page(viewport={"width": 1440, "height": 1180})
                take(page, f"http://127.0.0.1:{web.server_port}", folder)
                browser.close()
        finally:
            web.shutdown()
            web.server_close()


if __name__ == "__main__":
    main()
