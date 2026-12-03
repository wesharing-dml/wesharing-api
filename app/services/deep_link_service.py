from __future__ import annotations

from app.config.base_config import config


def _clean_path(path: str) -> str:
    return path.strip().lstrip("/")


def build_app_deep_link(path: str) -> str:
    scheme = (config.APP_DEEP_LINK_SCHEME or "wesharing").strip().rstrip(":/")
    return f"{scheme}://{_clean_path(path)}"


def build_universal_link(path: str) -> str | None:
    base_url = (config.APP_UNIVERSAL_LINK_BASE_URL or "").strip().rstrip("/")
    if not base_url:
        return None
    return f"{base_url}/{_clean_path(path)}"


def build_open_link(path: str) -> str | None:
    base_url = (config.APP_UNIVERSAL_LINK_BASE_URL or "").strip().rstrip("/")
    if not base_url:
        return None
    return f"{base_url}/open/{_clean_path(path)}"


def build_link_pair(path: str) -> dict[str, str | None]:
    return {
        "deep_link": build_app_deep_link(path),
        "universal_link": build_universal_link(path),
        "open_link": build_open_link(path),
    }


def space_link_pair(space_id: int | str) -> dict[str, str | None]:
    return build_link_pair(f"space/{space_id}")


def event_link_pair(event_id: int | str) -> dict[str, str | None]:
    return build_link_pair(f"event/{event_id}")


def user_profile_link_pair(user_id: int | str) -> dict[str, str | None]:
    return build_link_pair(f"profile/{user_id}")


def peer_group_invite_link_pair(peer_group_id: int | str, request_id: int | str) -> dict[str, str | None]:
    return build_link_pair(f"peer-group/{peer_group_id}/invite/{request_id}")


def talent_verification_link_pair(request_id: int | str) -> dict[str, str | None]:
    return build_link_pair(f"talent/{request_id}")


def space_verification_link_pair(request_id: int | str) -> dict[str, str | None]:
    return build_link_pair(f"space-verification/{request_id}")
