"""Compatibility import for applications using the original exhibit HTTP entry point."""
from malecns_backend.api.server import Handler, Server

__all__ = ["Handler", "Server"]
