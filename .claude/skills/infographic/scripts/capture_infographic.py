#!/usr/bin/env python3
"""Capture a full-page PNG screenshot of an HTML infographic using Playwright."""

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

# Chromium launch args for consistent, high-quality rendering
LAUNCH_ARGS = [
    # Lock output to sRGB — prevents washed-out colors on non-sRGB OS profiles (e.g. macOS Display P3)
    "--force-color-profile=srgb",
    # Disable LCD sub-pixel hinting — produces consistent grayscale antialiasing across environments
    "--font-render-hinting=none",
    # Prevent shared memory exhaustion in Docker/Linux containers
    "--disable-dev-shm-usage",
]

# Real Chrome UA ensures Google Fonts serves WOFF2 with full Unicode subsets
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def check_playwright():
    """Check if Playwright is installed and return helpful error if not."""
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
        return True
    except ImportError:
        print("Error: Playwright is not installed.", file=sys.stderr)
        print("Install it with:", file=sys.stderr)
        print("  pip install playwright && playwright install chromium", file=sys.stderr)
        return False


def route_font_request(route, allow_google_fonts: bool):
    """Allow the declared font provider only when explicitly enabled."""
    request = route.request
    url = urlsplit(request.url)
    valid_resource = (
        request.resource_type == "stylesheet"
        and url.netloc == "fonts.googleapis.com"
        and url.path in {"/css", "/css2"}
    ) or (
        request.resource_type == "font"
        and url.netloc == "fonts.gstatic.com"
        and url.path.startswith("/s/")
    )
    if not (allow_google_fonts and url.scheme == "https" and request.method == "GET" and valid_resource):
        route.abort()
        return

    try:
        response = route.fetch(max_redirects=0, timeout=10000)
    except Exception:
        route.abort()
        return
    if 200 <= response.status < 300:
        route.fulfill(response=response)
    else:
        route.abort()


def capture(
    input_html: str, output_png: str, width: int = 900, scale: int = 2,
    *, allow_google_fonts: bool = False,
):
    """Capture a full-page screenshot of the given HTML file."""
    from playwright.sync_api import sync_playwright

    input_path = Path(input_html).resolve()
    if not input_path.is_file():
        print(f"Error: Input file not found: {input_path}", file=sys.stderr)
        sys.exit(1)

    output_path = Path(output_png).resolve()
    if output_path == input_path:
        raise SystemExit("Error: use a separate path for the PNG output")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    document = input_path.read_text(encoding="utf-8")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, chromium_sandbox=True, args=LAUNCH_ARGS)
        context = browser.new_context(
            viewport={"width": width, "height": 800},
            device_scale_factor=scale,
            user_agent=USER_AGENT,
            java_script_enabled=False,
            offline=not allow_google_fonts,
            service_workers="block",
        )
        context.route("**/*", lambda route: route_font_request(route, allow_google_fonts))
        page = context.new_page()

        page.set_content(document, wait_until="load", timeout=30000)

        # Wait for all web fonts to finish loading via the Font Loading API
        page.evaluate("() => document.fonts.ready")

        # Measure actual content height and resize viewport to match —
        # avoids the full_page=True internal 1px resize bug (playwright#30149)
        # that can break vh units, sticky elements, and CSS Grid layouts
        content_height = page.evaluate(
            "() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)"
        )
        if not 1 <= content_height <= 8000:
            raise SystemExit("Error: infographic content must be between 1 and 8000 pixels tall")
        page.set_viewport_size({"width": width, "height": content_height})

        # Brief pause for layout reflow after viewport resize
        page.wait_for_timeout(100)

        # Capture with animations="disabled" — CSS animations are fast-forwarded
        # to their end state deterministically (no timing guesswork).
        # scale="device" is REQUIRED — without it, deviceScaleFactor is silently
        # ignored and the output renders at 1x.
        page.screenshot(
            path=str(output_path),
            type="png",
            scale="device",
            animations="disabled",
            clip={"x": 0, "y": 0, "width": width, "height": content_height},
        )

        actual_width = width * scale
        actual_height = content_height * scale

        context.close()
        browser.close()

    print(f"Screenshot saved: {output_path}")
    print(f"Dimensions: {actual_width}x{actual_height}px (at {scale}x scale)")


def main():
    parser = argparse.ArgumentParser(
        description="Capture a full-page PNG screenshot of an HTML infographic."
    )
    parser.add_argument("input", help="Path to the HTML infographic file")
    parser.add_argument(
        "output",
        nargs="?",
        default=None,
        help="Path for the PNG output (default: input name with .png extension)",
    )
    parser.add_argument(
        "--width", type=int, default=900, help="Viewport width in pixels (default: 900)"
    )
    parser.add_argument(
        "--scale", type=int, default=2, help="Device scale factor (default: 2 for retina)"
    )

    parser.add_argument(
        "--allow-google-fonts", action="store_true",
        help="Allow HTTPS Google Fonts requests during capture",
    )

    args = parser.parse_args()

    if not check_playwright():
        sys.exit(1)

    output = args.output
    if output is None:
        output = str(Path(args.input).with_suffix(".png"))

    capture(args.input, output, args.width, args.scale, allow_google_fonts=args.allow_google_fonts)


if __name__ == "__main__":
    main()
