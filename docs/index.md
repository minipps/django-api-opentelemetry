# Getting started

django-api-opentelemetry adds OpenTelemetry traces, metrics and error logs to a
Django project. It works with plain Django views, and shows extra detail for
Django Ninja and Django REST framework (DRF).

## 1. Install it

```bash
pip install "django-api-opentelemetry[otlp]"
```

The `otlp` extra lets the package send data to a collector for you. Leave it out
if your project already [sets up OpenTelemetry itself](production.md#if-you-already-use-opentelemetry).

Ninja and DRF are picked up automatically when they are installed. Add the
`ninja` or `drf` extra if you want pip to keep them on a version this package
has been tested with.

## 2. Add the app

```python
# settings.py
INSTALLED_APPS = [
    # ...
    "django_api_opentelemetry",
]
```

That is all the code most projects need. The app adds its own middleware to the
top of `MIDDLEWARE`.

## 3. Wrap your ASGI application

Skip this step if you use WSGI.

```python
# asgi.py
from django.core.asgi import get_asgi_application
from django_api_opentelemetry import instrument_asgi

application = instrument_asgi(get_asgi_application())
```

Telemetry is sent in batches. This makes sure the last batch is sent when the
server stops.

If you already wrap your application, or use
[django-asgi-lifespan](https://pypi.org/project/django-asgi-lifespan/), put
`instrument_asgi` on the outside. Your own startup and shutdown code runs as
before:

```python
# asgi.py
from django_asgi_lifespan.asgi import get_asgi_application
from django_api_opentelemetry import instrument_asgi

application = instrument_asgi(get_asgi_application())
```

## 4. Choose where to send the data

```bash
export DJANGO_API_OTEL_AUTO_CONFIGURE=true
export OTEL_SERVICE_NAME=my-api
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

Any backend that accepts OTLP over HTTP will do: an OpenTelemetry Collector,
Grafana, Jaeger and most hosted services.

No backend yet? This one runs on your machine and shows everything at
<http://localhost:3000>:

```bash
docker run --rm -p 3000:3000 -p 4318:4318 grafana/otel-lgtm
```

Start your site, open a page, and the request shows up within a few seconds.
Metrics are sent once a minute, so they take a little longer.

```{toctree}
:hidden:

self
configuration
telemetry
privacy
production
```
