"""Static-site visual/interaction checks. Secrets arrive only through env vars."""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import expect, sync_playwright


def main():
    origin = os.environ.get("ROCKO_PREVIEW_ORIGIN", "https://agentrocko.com")
    local = urlparse(origin).hostname in {"127.0.0.1", "localhost"}
    credentials = {
        "username": os.environ["ROCKO_PREVIEW_USERNAME"],
        "password": os.environ["ROCKO_PREVIEW_PASSWORD"],
        "origin": origin,
    }
    screenshot_dir = Path(os.environ["ROCKO_PREVIEW_SCREENSHOTS"])
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    results = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        anonymous = browser.new_context()
        response = anonymous.request.get(origin)
        assert response.status == (200 if local else 401), response.status
        if not local:
            assert "basic" in response.headers.get("www-authenticate", "").lower()
            for path in ["/site.js", "/assets/rocko-mascot.png", "/assets/fonts/barlow-condensed-bold.woff2", "/projects/", "/manual/", "/manual/04-work/", "/manual/manual.css"]:
                assert anonymous.request.get(origin + path).status == 401
        anonymous.close()
        context = browser.new_context(http_credentials=credentials)
        page = context.new_page()
        errors, requests = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: errors.append(message.text) if message.type == "error" and "401" not in message.text else None)
        page.on("request", lambda request: requests.append(request.url))
        for name, width, height in [
            ("desktop", 1440, 1000), ("wide", 1920, 1080),
            ("tablet", 1024, 900), ("mobile", 390, 844), ("narrow", 320, 740),
        ]:
            page.set_viewport_size({"width": width, "height": height})
            response = page.goto(origin, wait_until="networkidle")
            page.evaluate("document.fonts.ready")
            assert response.status == 200, response.status
            assert page.title() == "Agent Rocko — AI workspace for Windows"
            expect(page.locator("h1")).to_contain_text("AGENTS AT WORK.")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            assert page.evaluate("""() => {
                const image = document.querySelector('.hero-art img');
                return image.complete && image.naturalWidth === 1254 && image.naturalHeight === 1254
                    && image.getAttribute('src') === '/assets/rocko-mascot.png';
            }"""), name
            assert page.locator('link[rel="icon"]').get_attribute("href") == "/assets/rocko-mascot.png"
            assert page.evaluate("""() => {
                const image = document.querySelector('.brand-mark');
                return image.complete && image.naturalWidth === 1254
                    && image.getAttribute('src') === '/assets/rocko-mascot.png';
            }"""), name
            if width > 800:
                assert page.evaluate("""() => {
                    const art = document.querySelector('.hero-art').getBoundingClientRect();
                    return [...document.querySelectorAll('h1 > span')].every(span => {
                        const range = document.createRange();
                        range.selectNodeContents(span);
                        return range.getBoundingClientRect().right + 12 <= art.left;
                    });
                }"""), "Headline overlaps Rocko: " + name
                assert page.evaluate("""() => {
                    const art = document.querySelector('.hero-art').getBoundingClientRect();
                    const range = document.createRange();
                    range.selectNodeContents(document.querySelector('h1 > span'));
                    return art.left - range.getBoundingClientRect().right <= 120;
                }"""), "Headline drifts too far from Rocko: " + name
                assert page.evaluate("""() => {
                    const available = innerHeight - document.querySelector('.site-header').offsetHeight;
                    return [...document.querySelectorAll('main > section:not(:last-child)')]
                        .every(section => section.getBoundingClientRect().height >= available - 1);
                }"""), "Section shorter than the screen (visible seam): " + name
            assert page.evaluate("document.fonts.check(\"700 16px 'Barlow Condensed'\")"), name
            assert page.evaluate("""() => [...document.querySelectorAll('h1 > span')].every(span => {
                const range = document.createRange();
                range.selectNodeContents(span);
                const bounds = range.getBoundingClientRect();
                return bounds.left >= 0 && bounds.right <= innerWidth;
            })"""), "Clipped hero heading: " + name
            assert "noindex" in response.headers.get("x-robots-tag", "")
            assert response.headers.get("cache-control") == "no-store"
            page.screenshot(path=str(screenshot_dir / f"agentrocko-{name}-hero.png"))
            page.get_by_role("link", name="See what Rocko can do").click()
            expect(page.locator("#inside-rocko")).to_be_in_viewport()
            page.get_by_role("tab", name=re.compile("BUILD")).click()
            expect(page.locator("#panel-build")).to_be_visible()
            expect(page.locator("#panel-think")).to_be_hidden()
            page.get_by_role("tab", name=re.compile("CREATE")).click()
            expect(page.locator("#panel-create")).to_be_visible()
            expect(page.locator(".workspace-guide-list article")).to_have_count(5)
            page.locator("#tab-create").press("ArrowRight")
            expect(page.locator("#tab-think")).to_have_attribute("aria-selected", "true")
            page.locator("#tab-think").press("End")
            expect(page.locator("#tab-create")).to_have_attribute("aria-selected", "true")
            page.locator("#tab-create").press("Home")
            expect(page.locator("#tab-think")).to_have_attribute("aria-selected", "true")
            if page.locator(".desktop-nav").is_visible():
                page.locator(".desktop-nav").get_by_role("link", name="Release").click()
                expect(page.locator("#download")).to_be_in_viewport()
                expect(page.locator("#download")).to_contain_text("Not released yet")
                question = page.locator("#download details").filter(has=page.get_by_text("What hardware will I need?"))
                question.locator("summary").click()
                expect(question.locator("p")).to_be_visible()
            page.locator('#the-idea a[data-open-mode="build"]').click()
            expect(page.locator("#tab-build")).to_have_attribute("aria-selected", "true")
            expect(page.locator("#inside-rocko")).to_be_in_viewport()
            page.locator("#tab-think").click()
            page.locator("#inside-rocko").screenshot(path=str(screenshot_dir / f"agentrocko-{name}-explorer.png"))
            page.locator("#motion-toggle").click()
            expect(page.locator("body")).to_have_class("motion-off")
            expect(page.locator("#motion-label")).to_have_text("Motion off")
            page.screenshot(path=str(screenshot_dir / f"agentrocko-{name}-full.png"), full_page=True)
            # The choice persists for the session, so restore motion before the next viewport.
            page.locator("#motion-toggle").click()
            expect(page.locator("body")).to_have_class("motion-enabled")
            if width <= 800:
                page.locator("#menu-toggle").click()
                expect(page.locator("#mobile-nav")).to_be_visible()
                page.keyboard.press("Escape")
                expect(page.locator("#mobile-nav")).to_be_hidden()
                expect(page.locator("#menu-toggle")).to_be_focused()
                page.locator("#menu-toggle").click()
                page.locator("#mobile-nav").get_by_role("link", name="Inside Rocko").click()
                expect(page.locator("#mobile-nav")).to_be_hidden()
            results.append({"viewport": name, "status": response.status, "overflow": False, "tabs_and_motion": True})
        for name, width, height in [("projects-desktop", 1440, 1000), ("projects-mobile", 390, 844)]:
            page.set_viewport_size({"width": width, "height": height})
            response = page.goto(origin + "/projects/", wait_until="networkidle")
            page.evaluate("document.fonts.ready")
            assert response.status == 200, response.status
            assert page.title() == "Projects — Agent Rocko"
            expect(page.locator("h1")).to_contain_text("THE WORKSHOP.")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            assert "noindex" in response.headers.get("x-robots-tag", "")
            total = int(page.locator(".stat-grid dd").first.get_attribute("data-count"))
            entries = page.locator("#catalog > .repo")
            assert entries.count() == total >= 1, (entries.count(), total)
            assert page.locator(".feature").count() >= 1
            for project in ("Hermes on AMD", "Scoop Bucket"):
                item = page.locator(".repo").filter(has=page.get_by_role("link", name=project, exact=True))
                assert item.locator(".repo-desc").inner_text().strip(), project
            assert all(href.startswith("https://github.com/") for href in page.locator(".repo-name a").evaluate_all("links => links.map(link => link.href)"))
            games = page.locator('[data-filter="games"]')
            if games.count():
                games.click()
                expected = int(games.locator("span").inner_text())
                expect(page.locator("#catalog > .repo:not([hidden])")).to_have_count(expected)
                expect(page.locator("#catalog-status")).to_contain_text(f"Showing {expected}")
                page.locator('[data-filter="all"]').click()
            page.locator('[data-sort="name"]').click()
            names = page.locator("#catalog > .repo").evaluate_all("rows => rows.map(row => row.dataset.name)")
            assert names == sorted(names), names[:5]
            expect(page.locator('[data-sort="name"]')).to_have_attribute("aria-pressed", "true")
            page.screenshot(path=str(screenshot_dir / f"agentrocko-{name}-hero.png"))
            page.screenshot(path=str(screenshot_dir / f"agentrocko-{name}-full.png"), full_page=True)
            page.locator(".footer-teaser").get_by_role("link", name="Visit Agent Rocko").click()
            page.wait_for_url(origin + "/")
            expect(page.locator(".footer-teaser").get_by_role("link", name="See the projects")).to_have_attribute("href", "/projects/")
            results.append({"viewport": name, "status": 200, "overflow": False, "catalog": total})
        for name, width, height in [("manual-desktop", 1440, 1000), ("manual-mobile", 390, 844), ("manual-narrow", 320, 740)]:
            page.set_viewport_size({"width": width, "height": height})
            response = page.goto(origin + "/manual/", wait_until="networkidle")
            page.evaluate("document.fonts.ready")
            assert response.status == 200, response.status
            assert page.title() == "Manual — Agent Rocko"
            expect(page.locator("h1")).to_contain_text("THE MANUAL.")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            assert "noindex" in response.headers.get("x-robots-tag", "")
            if width > 800:
                assert page.evaluate("""() => {
                    const art = document.querySelector('.hero-stats').getBoundingClientRect();
                    return [...document.querySelectorAll('h1 > span')].every(span => {
                        const range = document.createRange();
                        range.selectNodeContents(span);
                        return range.getBoundingClientRect().right + 12 <= art.left;
                    });
                }"""), "Manual headline overlaps the figure: " + name
            assert page.evaluate("""() => [...document.querySelectorAll('h1 > span')].every(span => {
                const range = document.createRange();
                range.selectNodeContents(span);
                const bounds = range.getBoundingClientRect();
                return bounds.left >= 0 && bounds.right <= innerWidth;
            })"""), "Clipped manual heading: " + name
            expect(page.locator("#chapters .m-index a")).to_have_count(18)
            expect(page.locator("#find .m-wants a")).to_have_count(14)
            page.locator("#m-q").fill("speech")
            expect(page.locator("#m-results")).to_be_visible()
            assert page.locator("#m-results a").count() >= 3
            page.locator("#m-q").fill("zzzzqqq")
            expect(page.locator("#m-results .r-empty")).to_be_visible()
            page.locator("#m-q").press("Escape")
            expect(page.locator("#m-results")).to_be_hidden()
            page.screenshot(path=str(screenshot_dir / f"agentrocko-{name}-hero.png"))
            page.screenshot(path=str(screenshot_dir / f"agentrocko-{name}-full.png"), full_page=True)
            # every internal link on the landing page and on two heavy chapters resolves
            for target in ("/manual/", "/manual/03-chat/", "/manual/08-models/"):
                page.goto(origin + target, wait_until="networkidle")
                hrefs = sorted({h.split("#")[0] for h in page.locator("a[href^='/']").evaluate_all("links => links.map(link => link.getAttribute('href'))")})
                for href in hrefs:
                    assert context.request.get(origin + href).status == 200, href
            # chapter page: two reading modes, anchors into collapsed details
            response = page.goto(origin + "/manual/04-work/", wait_until="networkidle")
            assert response.status == 200
            assert page.title() == "Work — Agent Rocko Manual"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            page.evaluate("localStorage.removeItem('agentrocko-manual-mode')")
            page.reload(wait_until="networkidle")
            expect(page.locator(".m-page")).to_have_count(6)
            expect(page.locator(".m-page .plain")).to_have_count(6)
            expect(page.locator("details.m-detail[open]")).to_have_count(0)
            expect(page.locator(".m-mode[data-mode='quick']")).to_have_attribute("aria-pressed", "true")
            page.locator(".m-mode[data-mode='full']").click()
            expect(page.locator("details.m-detail[open]")).to_have_count(6)
            page.reload(wait_until="networkidle")
            expect(page.locator("details.m-detail[open]")).to_have_count(6)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name + " full detail"
            page.screenshot(path=str(screenshot_dir / f"agentrocko-{name}-chapter-full.png"))
            page.locator(".m-mode[data-mode='quick']").click()
            expect(page.locator("details.m-detail[open]")).to_have_count(0)
            expect(page.locator("#m-status")).to_contain_text("Quick read")
            page.goto(origin + "/manual/03-chat/#routing-notice", wait_until="networkidle")
            expect(page.locator("#routing-notice")).to_be_visible()
            expect(page.locator("#routing-notice")).to_be_in_viewport()
            page.evaluate("localStorage.removeItem('agentrocko-manual-mode')")
            page.goto(origin + "/manual/12-libraries/", wait_until="networkidle")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name + " libraries"
            if width <= 900:
                page.locator(".m-chapters > summary").click()
                page.locator(".m-chapters a[href=\"/manual/08-models/\"]").click()
                page.wait_for_url(origin + "/manual/08-models/")
            else:
                page.locator(".m-side a[href=\"/manual/08-models/\"]").click()
                page.wait_for_url(origin + "/manual/08-models/")
                expect(page.locator(".m-rail a")).to_have_count(11)
            results.append({"viewport": name, "status": 200, "overflow": False, "manual": True})
        for page_path in ("/", "/projects/"):
            page.set_viewport_size({"width": 1440, "height": 1000})
            page.goto(origin + page_path, wait_until="networkidle")
            page.locator(".desktop-nav").get_by_role("link", name="Manual", exact=True).click()
            page.wait_for_url(origin + "/manual/")
        page.goto(origin, wait_until="networkidle")
        page.get_by_role("link", name="New here? Read the manual").click()
        page.wait_for_url(origin + "/manual/")
        page.goto(origin, wait_until="networkidle")
        expect(page.locator(".footer-teaser").get_by_role("link", name="Read the manual")).to_have_attribute("href", "/manual/")
        for resource, expected in [
            ("/style.css", 200), ("/site.js", 200), ("/manual/manual.js", 200), ("/manual/search-index.js", 200), ("/assets/rocko-mascot.png", 200),
            ("/assets/fonts/barlow-condensed-bold.woff2", 200),
            ("/.env", 404), ("/deploy/install.sh", 404),
            ("/branding/rocko-cyborg-round-2-2026-10-04/15-cobalt-cyborg-bold-mark.png", 404),
        ]:
            response = context.request.get(origin + resource)
            assert response.status == expected, (resource, response.status)
        reduced = browser.new_context(http_credentials=credentials, reduced_motion="reduce", viewport={"width": 390, "height": 844})
        reduced_page = reduced.new_page()
        reduced_page.goto(origin, wait_until="networkidle")
        expect(reduced_page.locator("body")).to_have_class("motion-off")
        expect(reduced_page.locator("#motion-toggle")).to_be_disabled()
        expect(reduced_page.locator("#motion-label")).to_have_text("Motion reduced")
        assert reduced_page.evaluate("getComputedStyle(document.querySelector('.reveal')).opacity") == "1"
        assert reduced_page.evaluate("getComputedStyle(document.documentElement).scrollBehavior") == "auto"
        reduced.close()
        no_js = browser.new_context(http_credentials=credentials, java_script_enabled=False, viewport={"width": 390, "height": 844})
        no_js_page = no_js.new_page()
        no_js_page.goto(origin, wait_until="networkidle")
        for panel in ["#panel-think", "#panel-build", "#panel-create"]:
            expect(no_js_page.locator(panel)).to_be_visible()
        expect(no_js_page.locator("#motion-toggle")).to_be_hidden()
        no_js_page.goto(origin + "/manual/04-work/", wait_until="networkidle")
        expect(no_js_page.locator(".m-modes")).to_be_hidden()
        expect(no_js_page.locator(".plain").first).to_be_visible()
        no_js_page.locator(".m-detail > summary").first.click()
        expect(no_js_page.locator(".m-detail-body").first).to_be_visible()
        no_js.close()
        assert all(urlparse(url).netloc == urlparse(origin).netloc for url in requests), "External request detected"
        assert not errors, errors
        context.close()
        browser.close()
    print(json.dumps({"checks": results, "reduced_motion": True, "no_js_content": True, "external_requests": 0, "errors": 0, "screenshots": str(screenshot_dir)}))


if __name__ == "__main__":
    main()
