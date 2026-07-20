"""One-time LOCAL Garmin login -> save tokens -> print a portable secret.

Run this on your own machine (it handles MFA interactively). NEVER run it in the
cloud — it uses your Garmin password. It prints the ``GARMY_TOKENS`` blob (a
base64 tar.gz of the token dir) to paste into your GitHub Actions secret.

    python scripts/mint_tokens.py            # prompts for email/password/MFA
    python scripts/mint_tokens.py > blob.txt # capture the blob (stdout only)

Credentials are read from GARMIN_EMAIL / GARMIN_PASSWORD (.env or env) if set,
otherwise prompted. Regenerate and re-upload when the refresh token expires.
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path

# Allow running as a plain script from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from garmy import AuthClient  # noqa: E402

from velo.config import settings  # noqa: E402
from velo.tokens import default_token_dir, pack_token_dir  # noqa: E402


def main() -> int:
    email = settings.garmin_email or input("Garmin email: ").strip()
    password = settings.garmin_password or getpass.getpass("Garmin password: ")

    token_dir = default_token_dir()
    token_dir.mkdir(parents=True, exist_ok=True)

    auth = AuthClient(token_dir=str(token_dir))
    print(f"Logging in as {email} ...", file=sys.stderr)
    auth.login(email, password, prompt_mfa=lambda: input("MFA code: ").strip())
    auth.save_tokens()
    print(f"Tokens saved to {token_dir}", file=sys.stderr)

    blob = pack_token_dir(token_dir)
    print("\n=== Copy the single line below into the GARMY_TOKENS secret ===\n", file=sys.stderr)
    print(blob)  # stdout only, so `> blob.txt` captures just the blob
    print(f"\n=== end ({len(blob)} chars) ===", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
