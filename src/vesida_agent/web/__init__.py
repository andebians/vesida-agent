"""Lightweight stdlib HTTP server for Vesida Agent config, health, and live bench."""

from vesida_agent.web.server import create_web_server

__all__ = ["create_web_server"]
