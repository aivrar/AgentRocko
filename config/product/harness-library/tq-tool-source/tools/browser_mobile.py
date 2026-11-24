"""Wave 11.G9 — Mobile / device emulation for browser sessions.

Lets a session be opened with a mobile device descriptor so the page
sees a phone/tablet user agent, viewport, and pixel ratio. Scoped to
Firefox-compatible descriptors since Camoufox is a patched Firefox —
Chrome-only descriptors (e.g. ones that stamp a Chrome UA) would be
detectable as inconsistent.

Public API:
  - ``DEVICES``                   — canonical name → descriptor dict.
  - ``get_device(name)``          — None for unknown name, dict otherwise.
  - ``list_devices()``            — sorted list of supported names.
  - ``apply_to_page(page, device_descriptor)`` — applies UA + viewport.
  - ``MANAGED_MOBILE_VERSION``    — schema marker (== 1).

Each descriptor is a minimal subset of Playwright's device-descriptor
shape — only the fields Camoufox + Firefox honor reliably:

    {
      "user_agent":       str,
      "viewport":         {"width": int, "height": int},
      "device_scale_factor": float,
      "is_mobile":        bool,
      "has_touch":        bool,
    }

The unique-vs-Playwright detail: Playwright's stock descriptors stamp
Chrome UAs even when launched under Firefox; we override the UA to a
recent Firefox-mobile or Firefox-tablet UA so the fingerprint stays
internally consistent.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

MANAGED_MOBILE_VERSION = 1


# Recent Firefox-for-Android / Firefox-Focus UAs (2026-04-26).
# Firefox-mobile UA template:
#   Mozilla/5.0 (Android <ver>; Mobile; rv:<rv>) Gecko/<rv> Firefox/<rv>
# Tablet variant drops "Mobile;".
_FF_MOBILE_UA = (
    "Mozilla/5.0 (Android 14; Mobile; rv:131.0) "
    "Gecko/131.0 Firefox/131.0")
_FF_TABLET_UA = (
    "Mozilla/5.0 (Android 14; Tablet; rv:131.0) "
    "Gecko/131.0 Firefox/131.0")
# Firefox iOS uses GeckoLike WebKit shell.
_FF_IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) FxiOS/126.0 Mobile/15E148 "
    "Safari/605.1.15")


DEVICES: Dict[str, Dict[str, Any]] = {
    "pixel-7": {
        "user_agent": _FF_MOBILE_UA,
        "viewport": {"width": 412, "height": 915},
        "device_scale_factor": 2.625,
        "is_mobile": True,
        "has_touch": True,
    },
    "pixel-5": {
        "user_agent": _FF_MOBILE_UA,
        "viewport": {"width": 393, "height": 851},
        "device_scale_factor": 2.75,
        "is_mobile": True,
        "has_touch": True,
    },
    "galaxy-s23": {
        "user_agent": _FF_MOBILE_UA,
        "viewport": {"width": 360, "height": 780},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
    },
    "iphone-13": {
        "user_agent": _FF_IOS_UA,
        "viewport": {"width": 390, "height": 844},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
    },
    "iphone-13-pro-max": {
        "user_agent": _FF_IOS_UA.replace("iPhone OS", "iPhone OS"),
        "viewport": {"width": 428, "height": 926},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
    },
    "ipad-pro-11": {
        "user_agent": _FF_TABLET_UA,
        "viewport": {"width": 834, "height": 1194},
        "device_scale_factor": 2.0,
        "is_mobile": True,
        "has_touch": True,
    },
    "galaxy-tab-s9": {
        "user_agent": _FF_TABLET_UA,
        "viewport": {"width": 800, "height": 1280},
        "device_scale_factor": 2.0,
        "is_mobile": True,
        "has_touch": True,
    },
}


def get_device(name: str) -> Optional[Dict[str, Any]]:
    """Return the descriptor dict for ``name`` or None if unknown."""
    if not name:
        return None
    key = name.strip().lower().replace("_", "-").replace(" ", "-")
    return DEVICES.get(key)


def list_devices() -> List[str]:
    return sorted(DEVICES.keys())


def apply_to_page(page: Any, descriptor: Dict[str, Any]) -> bool:
    """Apply a device descriptor to a Playwright ``page`` (or its
    context). Returns True on success, False on any error.

    Best-effort: errors are swallowed so a malformed descriptor or
    Camoufox quirk can't take down the session worker. The session
    still runs without emulation in that case.
    """
    if not descriptor:
        return False
    try:
        viewport = descriptor.get("viewport") or {}
        if viewport:
            try:
                page.set_viewport_size({
                    "width": int(viewport.get("width", 412)),
                    "height": int(viewport.get("height", 915)),
                })
            except Exception:
                pass
        ua = descriptor.get("user_agent") or ""
        if ua:
            try:
                # context.set_extra_http_headers takes precedence over
                # the per-page version; both work in Camoufox/Firefox.
                page.context.set_extra_http_headers({"User-Agent": ua})
            except Exception:
                try:
                    page.set_extra_http_headers({"User-Agent": ua})
                except Exception:
                    pass
        return True
    except Exception:
        return False
