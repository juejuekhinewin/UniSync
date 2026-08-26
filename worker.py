"""Huey worker entry point: ``huey_consumer.py worker.huey``."""
from app.extensions import huey
from app.tasks import maintenance  # noqa: F401

# Task modules register their decorators when imported.
from app.tasks import pipeline  # noqa: F401,E402

__all__ = ["huey"]
