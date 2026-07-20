"""Build an authenticated garmy ``APIClient`` from stored OAuth tokens.

No password is used at runtime — tokens are minted locally once
(``scripts/mint_tokens.py``) and restored here; garmy refreshes the OAuth2
token automatically.
"""

from __future__ import annotations

from garmy import APIClient, AuthClient

from .tokens import ensure_tokens_present


def build_api_client() -> APIClient:
    token_dir = ensure_tokens_present()
    auth = AuthClient(token_dir=str(token_dir))
    auth.load_tokens()  # raises if no tokens are present in token_dir
    return APIClient(auth_client=auth)
