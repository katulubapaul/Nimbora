"""Nimbora control plane."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("nimbora")
except PackageNotFoundError:  # pragma: no cover - only when running from an uninstalled tree
    __version__ = "0.0.0+unknown"
