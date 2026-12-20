"""Run with Python Playwright and Chromium after npm run build. No daemon or USB required."""

import gzip
import mimetypes
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright


DIST = Path(__file__).resolve().parents[1] / "dist"
URL = "http://127.0.0.1:19991/demo/"
DEVICE = dict(serial="TEST01", product="blink(1) mk2", firmware=204,
              connection="online", capabilities=["set", "sequence", "cancel", "hold"],
              queue_depth=0, observed=None)
PREVIEW = dict(sequence=dict(timing="serial", repeat=1, on_finish="hold",
                             steps=[dict(targets=[dict(led=0, color="#112233")],
                                         fade_ms=0, hold_ms=0)]),
               total_steps=1, nominal_duration_ms=0, required_capabilities=["set"],
               device_check=dict(status="supported"))


def check_response(browser, status, code, expected, locale="en"):
    posts, lookups, errors = [], [], []

    def intercept(route):
        request = route.request
        url = urlparse(request.url)
        if url.netloc != urlparse(URL).netloc:
            return route.abort()
        path = url.path
        if path.startswith("/demo/"):
            asset = (DIST / (path[6:] or "index.html")).resolve()
            if not asset.is_relative_to(DIST) or not asset.is_file():
                return route.abort()
            body = asset.read_bytes()
            if body.startswith(b"\x1f\x8b"):
                body = gzip.decompress(body)
            return route.fulfill(body=body, content_type=mimetypes.guess_type(asset.name)[0]
                                 or "application/octet-stream")
        if path == "/v1/jobs" and request.method == "POST":
            posts.append(request.post_data_json["id"])
            if expected == "suppressed" and len(posts) == 2:
                job = dict(id=posts[-1], serial=DEVICE["serial"], status="succeeded",
                           total_steps=1, completed_steps=1, created_at="2026-01-01T00:00:00Z",
                           finished_at="2026-01-01T00:00:01Z")
                return route.fulfill(status=200, json=job, headers={"Location": "/v1/jobs/" + posts[-1]})
            if not status:
                return route.abort()
            return route.fulfill(status=status, json={"error": {"code": code, "message": "test reply"}})
        if path.startswith("/v1/jobs/"):
            lookups.append((request.method, path))
            return route.fulfill(status=404, json={"error": {"code": "not_found", "message": "missing"}})
        fixtures = {"/v1/devices": [DEVICE], "/v1/devices/TEST01": DEVICE,
                    "/v1/preview": PREVIEW, "/v1/colors/resolve": {"color": "#112233"},
                    "/v1/colors": [], "/v1/patterns": []}
        return route.fulfill(json=fixtures.get(path, {}))

    page = browser.new_page(service_workers="block")
    page.add_init_script(f"localStorage.setItem('nb1.web.locale.v1', '{locale}')")
    page.route("**/*", intercept)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(6000)
    page.goto(URL, wait_until="domcontentloaded")
    play = page.locator("#play")
    history = "nb1.web.job.v1.history"
    page.evaluate("key => sessionStorage.setItem(key, '[{}]')", history)
    play.click()
    if expected == "unknown":
        expect(page.locator("#job-status")).to_have_attribute("data-state", "unknown")
        expect(play).to_be_disabled()
        expect(page.locator("#play-recovery")).to_be_visible()
        expect(page.locator("#play-feedback")).to_contain_text("record unavailable")
        assert lookups == [("GET", "/v1/jobs/" + posts[0])], lookups
    else:
        expect(page.locator("#job-status")).to_have_text("未启动" if locale == "zh-CN" else "Not started")
        expect(play).to_be_enabled()
        expect(page.locator("#play-recovery")).to_be_hidden()
        if expected == "suppressed":
            expect(page.locator("#play-feedback")).to_have_text(
                "当前策略已禁止播放。" if locale == "zh-CN" else "Playback is disabled by the current policy.")
            expect(page.locator("#error-detail")).to_contain_text("423 playback_suppressed: test reply")
            expect(page.locator("#query")).to_be_disabled()
            expect(page.locator("#job-id")).to_have_text("—")
            if locale == "en":
                page.locator("#locale-select").click()
                page.locator('#locale-options [data-locale="zh-CN"]').click()
                expect(page.locator("#play-feedback")).to_have_text("当前策略已禁止播放。")
                with page.expect_response("**/v1/devices/TEST01"):
                    page.locator("#refresh").click()
                expect(play).to_be_enabled()
                assert len(posts) == 1 and not lookups
                play.click()
                expect(page.locator("#job-status")).to_have_attribute("data-state", "succeeded")
                assert len(posts) == 2 and posts[0] != posts[1]
                assert page.evaluate("key => sessionStorage.getItem(key)", history) == "[{}]"
            page.reload(wait_until="domcontentloaded")
            expect(play).to_be_enabled()
            expect(page.locator("#play-recovery")).to_be_hidden()
        assert not lookups, lookups
    assert len(posts) == (2 if expected == "suppressed" and locale == "en" else 1), posts
    assert not errors, errors
    page.close()
    print(status, code, locale, expected, "passed", flush=True)


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        for language in ("en", "zh-CN"):
            check_response(browser, 423, "playback_suppressed", "suppressed", language)
        check_response(browser, 409, "device_busy", "rejected")
        check_response(browser, 423, "other_lock", "unknown")
        check_response(browser, 423, None, "unknown")
        check_response(browser, 503, "playback_suppressed", "unknown")
        check_response(browser, 0, None, "unknown")
        browser.close()
