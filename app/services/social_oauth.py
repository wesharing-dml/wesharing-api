"""Shared value objects for OAuth providers.

Provider access, refresh, and ID tokens are intentionally short-lived values:
they are never persisted, returned from DML APIs, or logged.
"""

from __future__ import annotations

from dataclasses import dataclass


class OAuthProviderError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class OAuthIdentity:
    account_id: str
    # Apple only returns email on the user's first authorization. Existing
    # accounts must therefore be found by the immutable provider account ID
    # even when a later identity token has no email claim.
    email: str | None
