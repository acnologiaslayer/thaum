"""Shared test config.

Force a deterministic catalog for the whole suite: disable service
auto-detection *before thaum is imported* so tests run against the static
DEFAULT_MODELS regardless of what is connected on the machine (Ollama, keys).
"""
import os

# Must be set before any `import thaum.config`, which happens at test collection.
os.environ.setdefault("THAUM_NO_AUTODETECT", "1")
