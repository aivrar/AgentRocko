"""Design-review screenshots of the local preview at many window sizes (local QA only; never deployed).

Usage (preview server running on 127.0.0.1:18765):
    python tests/capture_views.py OUT_DIR [--page projects/] [--motion] [--sizes 1920x1080,390x844]

Pass the page without a leading slash: Git Bash rewrites "/projects/" into a Windows path.

Writes <size>-view.png (what fits on screen) and <size>-full.png (whole page) per size.
Without --motion the OS reduced-motion preference is emulated, so everything is in its final state.
Note: full-page shots render the sticky header and skip link mid-page; that is a capture artifact.
"""
import argparse
from pathlib import Path
from playwright.sync_api import sync_playwright

DEFAULT_SIZES = "2560x1440,1920x1080,1440x900,1280x800,1024x768,768x1024,390x844,320x740"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("--origin", default="http://127.0.0.1:18765")
    parser.add_argument("--page", default="/")
    parser.add_argument("--sizes", default=DEFAULT_SIZES)
    parser.add_argument("--motion", action="store_true", help="keep motion on and wait for the intro to finish")
    arguments = parser.parse_args()
    page_path = "/" + arguments.page.lstrip("/")
    out = Path(arguments.out)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        for size in arguments.sizes.split(","):
            width, height = (int(value) for value in size.split("x"))
            context = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="no-preference" if arguments.motion else "reduce")
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(arguments.origin + page_path, wait_until="networkidle")
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(3000 if arguments.motion else 300)
            overflow = page.evaluate("document.documentElement.scrollWidth > innerWidth")
            page.screenshot(path=str(out / f"{size}-view.png"))
            page.screenshot(path=str(out / f"{size}-full.png"), full_page=True)
            print(f"{size}: {'HORIZONTAL OVERFLOW' if overflow else 'ok'}{' errors=' + str(errors) if errors else ''}")
            context.close()
        browser.close()
    print("Screenshots in", out)


if __name__ == "__main__":
    main()
