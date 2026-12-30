"""Looks at the page in a real browser. Skipped unless Playwright is installed."""
import os
import threading

import pytest

import demo
from qbthistory import server

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    path = tmp_path_factory.mktemp("page") / "demo.db"
    live, _ = demo.build(path)
    web = server.Server(("127.0.0.1", 0), None)
    port = web.server_port
    web.RequestHandlerClass = server.make_handler(path, port, live)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    web.shutdown()
    web.server_close()


@pytest.fixture
def page(site):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME") or None)
        page = browser.new_page(viewport={"width": 1440, "height": 1300},
                                timezone_id="America/New_York")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(site)
        page.wait_for_selector("#tb tr")
        yield page
        browser.close()
        assert errors == []


def drag(page, selector, start, end):
    box = page.locator(selector).bounding_box()
    y = box["y"] + 100
    page.mouse.move(box["x"] + start, y)
    page.mouse.down()
    page.mouse.move(box["x"] + end, y, steps=6)
    page.mouse.up()
    page.mouse.move(3, 3)


def test_every_range_style_and_chart(page):
    for label in ("Ratio", "Total upload", "Downloaders", "Seeders"):
        page.click(f'#views >> text="{label}"')
    assert page.locator("#charts svg").count() == 7
    for style in ("Bars", "Lines"):
        page.click(f"#styles >> text={style}")
        for button in page.locator("#ranges button:not([data-k=custom])").all():
            button.click()
            page.wait_for_timeout(200)
    assert page.evaluate("data.torrents.every(t => t.total.at(-1) === t.life)")


def pick(page, button):
    with page.expect_response("**/api/view?*"):
        page.click(button)
    page.wait_for_timeout(100)


def test_zoom_and_the_back_button(page):
    drag(page, "#c-up", 800, 1000)
    page.wait_for_selector("#window:visible")
    assert page.inner_text("#details [data-k=auto]") == "Auto (2 s)"
    zoomed = page.url
    page.go_back()
    page.wait_for_selector("#window", state="hidden")
    assert page.get_attribute("#ranges [data-k=live]", "aria-pressed") == "true"
    page.goto(zoomed)  # as a bookmark
    page.wait_for_selector("#tb tr")
    assert page.evaluate("data.step") == 2


def test_the_chosen_button_stays_readable_under_the_pointer(page):
    look = "e => [getComputedStyle(e).color, getComputedStyle(e).backgroundColor]"
    button = page.locator("#ranges [data-k=live]")
    before = button.evaluate(look)
    button.hover()
    assert button.evaluate(look) == before


def test_opens_on_live_but_a_refresh_stays_put(page, site):
    pick(page, "#ranges [data-k='7d']")
    page.reload()
    page.wait_for_selector("#tb tr")
    assert page.evaluate("view.last") == "7d"
    page.goto(site)
    page.wait_for_selector("#tb tr")
    assert page.evaluate("view.last") == "live"


def test_every_detail_in_every_range(page):
    for style in ("Bars", "Lines"):
        for name in ("live", "6h", "24h", "7d", "90d", "all"):
            pick(page, f"#ranges [data-k='{name}']")
            page.click(f"#styles >> text={style}")
            assert page.evaluate("view.detail") == "auto"
            for button in page.locator("#details button:enabled:not([data-k=auto])").all():
                want = button.get_attribute("data-k")
                with page.expect_response("**/api/view?*"):
                    button.click()
                page.wait_for_function("k => data.detail === k", arg=want)
                got = page.evaluate("[data.starts.length, data.starts[1] - data.starts[0]]")
                assert got[0] <= 2110
                size = {"2s": 2, "10s": 10, "1min": 60, "5min": 300}.get(want)
                assert not size or got[1] == size


def test_custom_window_and_arrows(page):
    page.click("#ranges [data-k=custom]")
    page.fill("#from", page.evaluate("forInput(Date.now() / 1000 - 10 * 86400)"))
    page.fill("#to", page.evaluate("forInput(Date.now() / 1000 - 11 * 86400)"))
    page.click("#window button")
    assert "after the start" in page.inner_text("#windowNote")
    page.fill("#to", page.evaluate("forInput(Date.now() / 1000 - 9 * 86400)"))
    pick(page, "#window button")
    assert page.evaluate("view.to - view.from") == 86400
    assert page.locator("#details [data-k='2s']").is_disabled()
    pick(page, "#details [data-k='1h']")
    pick(page, "#earlier")
    assert page.evaluate("[view.detail, data.starts.length >= 24]") == ["1h", True]
    assert page.evaluate("Math.round((Date.now() / 1000 - view.to) / 86400)") == 10

    pick(page, "#ranges [data-k='24h']")
    assert page.locator("#later").is_disabled()
    pick(page, "#earlier")
    assert page.evaluate("Math.round((Date.now() / 1000 - view.to) / 3600)") == 24
    pick(page, "#later")
    assert page.evaluate("view.last") == "24h"


def test_compare_and_filter(page):
    page.click("#tb tr:nth-child(1) td:nth-child(4)")
    page.click("#tb tr:nth-child(2) td:nth-child(4)")
    assert page.locator("#tb tr.on").count() == 2 and page.evaluate("slots.size") == 2
    page.click("text=Show all")
    page.select_option("#cat", "=Films")
    assert page.locator("#tb tr").count() == 3


def test_columns_resize_under_the_pointer_and_are_remembered(page):
    grip = page.locator("#th th:nth-child(1) .grip")
    grip.scroll_into_view_if_needed()
    box = grip.bounding_box()
    page.mouse.move(box["x"] + 5, box["y"] + 10)
    page.mouse.down()
    page.mouse.move(box["x"] - 75, box["y"] + 10, steps=5)
    assert abs(grip.bounding_box()["x"] - (box["x"] - 80)) <= 1
    page.mouse.up()
    width = page.locator("#th th:nth-child(1)").evaluate("e => e.offsetWidth")
    page.reload()
    page.wait_for_selector("#tb tr")
    assert page.locator("#th th:nth-child(1)").evaluate("e => e.offsetWidth") == width


def test_insights_and_narrow_windows(page, site):
    page.set_viewport_size({"width": 700, "height": 900})
    for path in ("/", "/insights"):
        page.goto(site + path)
        page.wait_for_selector("tbody tr")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
