---
name: Playwright browser runtime
description: Use the installed Chromium executable for real-browser tests in this Replit workspace.
---

The Replit browser executable is available at `/repl/tools/bin/chromium`. The Python Playwright package may be installed while its own browser cache is empty. Its Node driver may also need `LD_LIBRARY_PATH` to include a Nix `gcc-*-lib/lib` directory containing `libatomic.so.1`.

**Why:** A default Playwright launch can fail because the expected downloaded headless shell is missing even though a compatible system Chromium is already installed.

**How to apply:** Check `command -v chromium`, locate `libatomic.so.1` under `/nix/store` if the Playwright driver reports it missing, then launch Chromium with `executable_path="/repl/tools/bin/chromium"` and `args=["--no-sandbox"]`. Install a browser only if the system executable is absent.
