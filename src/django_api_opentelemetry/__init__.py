"""OpenTelemetry for Django, Django Ninja and Django REST framework."""

from importlib.metadata import version

from ._asgi import instrument_asgi
from ._export import shutdown

__version__ = version("django-api-opentelemetry")

__all__ = ["__version__", "instrument_asgi", "shutdown"]
