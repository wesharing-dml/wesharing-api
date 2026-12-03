"""Public QR landing only. Authentication and attendance stay inside the app."""
import base64
import hashlib
import json
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from app.config.base_config import config
from app.config.brand import brand
from app.services.deep_link_service import build_universal_link

router = APIRouter()
STATIC = Path(__file__).resolve().parents[1] / "static"


def _json_for_script(value) -> str:
    return json.dumps(value).replace("<", "\\u003c")


def _logo_img() -> str:
    # BRAND_LOGO_PATH 의 PNG 를 data URI 로 넣는다 (CSP 는 img-src data: 만 허용)
    if not brand.LOGO_PATH:
        return ""
    try:
        data = base64.b64encode(Path(brand.LOGO_PATH).read_bytes()).decode()
    except OSError:
        return ""
    return f'<img class="logo" src="data:image/png;base64,{data}" alt="{escape(brand.NAME_KO)}">'


def qr_entry_link(*, app_open: bool = False) -> str | None:
    base = ((getattr(config, "QR_APP_OPEN_BASE_URL", "") if app_open else "") or getattr(config, "QR_ENTRY_BASE_URL", "") or "").strip().rstrip("/")
    link = f"{base}/entry/check-in" if base else build_universal_link("entry/check-in")
    parsed = urlsplit(link or "")
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None
    return link


@router.get("/entry/check-in", include_in_schema=False)
async def qr_entry_page():
    html = (STATIC / "qr_entry.html").read_text()
    html = html.replace("__APP_LINK_JSON__", _json_for_script(qr_entry_link(app_open=True) or ""))
    html = html.replace("__BRAND_NAME_KO_JSON__", _json_for_script(brand.NAME_KO))
    html = html.replace("__APP_SCHEME_JSON__", _json_for_script(config.APP_DEEP_LINK_SCHEME))
    html = html.replace("__ANDROID_PACKAGE_JSON__", _json_for_script(brand.ANDROID_PACKAGE_NAME))
    html = html.replace("__BRAND_NAME_KO__", escape(brand.NAME_KO))
    html = html.replace("__LOGO_IMG__", _logo_img())
    html = html.replace("__IOS_STORE_URL__", escape(brand.QR_IOS_STORE_URL))
    html = html.replace("__ANDROID_STORE_URL__", escape(brand.QR_ANDROID_STORE_URL))
    is_dev = str(getattr(config, "ENV_PROFILE", "")).lower() in {"dev", "develop", "development"}
    html = html.replace("__IS_DEV_JSON__", json.dumps(is_dev))
    # The production-store banner must not open/install a production app in DEV.
    # No app-argument: fragment tokens are unavailable to the server and must
    # never be moved into query parameters for banner context. Rescan after install.
    banner = f'<meta name="apple-itunes-app" content="app-id={escape(brand.IOS_APP_STORE_ID)}">' if not is_dev and brand.IOS_APP_STORE_ID else ""
    html = html.replace("__SMART_APP_BANNER__", banner)
    # The only script/style are local, immutable template contents. No trackers,
    # remote assets, API calls, persistent storage, or automatic app launches.
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    style = html.split("<style>", 1)[1].split("</style>", 1)[0]
    digest = lambda value: base64.b64encode(hashlib.sha256(value.encode()).digest()).decode()
    return HTMLResponse(html, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'none'; img-src data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
            f"script-src 'sha256-{digest(script)}'; style-src 'sha256-{digest(style)}'",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    })
