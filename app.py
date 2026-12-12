"""Vercel entry point: Vercel loads the FastAPI app named ``app`` from this file.

The app is the same one ``policy-system serve`` runs. The repository is chosen from the
environment when the first request arrives, as on any other host.
"""

from policy_system.interfaces.cli import app

__all__ = ["app"]
