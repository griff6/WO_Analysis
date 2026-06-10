#!/usr/bin/env python3
"""Run the MO time report locally using Odoo settings from wix-odoo-webhook."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import odoo_mo_time_report


DEFAULT_WIX_REPO = Path(__file__).resolve().parents[1] / "Lead Tools" / "wix-odoo-webhook"
DEFAULT_PROFILE = "active"


def _load_accounting_profile(wix_repo: Path) -> tuple[str, str] | None:
    source = (wix_repo / "odoo_connector.py").read_text(encoding="utf-8")
    usernames = re.findall(r"#ODOO_USERNAME\s*=\s*'([^']+)'", source)
    passwords = re.findall(r"#ODOO_PASSWORD\s*=\s*'([^']+)'", source)
    if not usernames or not passwords:
        return None
    return usernames[0], passwords[0]


def main() -> int:
    wix_repo = Path(os.getenv("WIX_ODOO_WEBHOOK_REPO") or DEFAULT_WIX_REPO).expanduser().resolve()
    if not wix_repo.exists():
        print(f"Could not find wix-odoo-webhook repo at {wix_repo}", file=sys.stderr)
        return 2

    sys.path.insert(0, str(wix_repo))
    try:
        import odoo_connector  # type: ignore[import-not-found]
    except Exception as exc:
        print(f"Could not import odoo_connector from {wix_repo}: {exc}", file=sys.stderr)
        return 2

    profile = (os.getenv("WIX_ODOO_CREDENTIAL_PROFILE") or DEFAULT_PROFILE).strip().lower()
    username = odoo_connector.ODOO_USERNAME
    password = odoo_connector.ODOO_PASSWORD
    if profile == "accounting":
        accounting_profile = _load_accounting_profile(wix_repo)
        if not accounting_profile:
            print("Could not find the accounting credential profile in odoo_connector.py", file=sys.stderr)
            return 2
        username, password = accounting_profile
    elif profile != "active":
        print("WIX_ODOO_CREDENTIAL_PROFILE must be 'accounting' or 'active'", file=sys.stderr)
        return 2

    os.environ.setdefault("ODOO_URL", odoo_connector.ODOO_URL)
    os.environ.setdefault("ODOO_DB", odoo_connector.ODOO_DB)
    os.environ.setdefault("ODOO_USERNAME", username)
    os.environ.setdefault("ODOO_PASSWORD", password)

    return odoo_mo_time_report.main()


if __name__ == "__main__":
    raise SystemExit(main())
