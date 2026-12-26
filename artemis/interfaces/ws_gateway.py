"""WebSocket & REST Gateway entry-point for Autonomous eBay Shopping Assistant.
Maintains backwards compatibility with standard runners by exposing the FastAPI app.
"""

from artemis.gateway.server import app

__all__ = ["app"]
