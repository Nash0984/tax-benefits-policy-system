"""Load private browser state captured after a genuine Auth0 login."""
from pathlib import Path


def authenticated_context(browser, identity: dict, origin: str, **kwargs):
    state = Path(identity["storage_state"]).expanduser().resolve()
    if not state.is_file() or state.stat().st_mode & 0o077:
        raise ValueError("Auth0 browser state must be a private mode-0600 file.")
    context = browser.new_context(storage_state=str(state), **kwargs)
    result = context.request.get(origin + "/api/v1/staff/me")
    if result.status != 200:
        context.close()
        raise AssertionError("A genuine, current Auth0 login is required; authenticate again.")
    principal = result.json()
    if (
        principal["subject"] != identity["user_id"]
        or principal["organization_id"] != identity["organization"]
        or principal["role"] != identity["role"]
    ):
        context.close()
        raise AssertionError("The server identity differs from the approved test identity.")
    return context
