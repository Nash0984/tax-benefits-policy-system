"""Package CLI entrypoint (`python3 -m policy_system`)."""

from __future__ import annotations

from policy_system.web_app.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
