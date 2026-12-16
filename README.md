# django-api-opentelemetry

OpenTelemetry traces, metrics and error logs for Django, with extra detail for
[Django Ninja](https://django-ninja.dev/) and
[Django REST framework](https://www.django-rest-framework.org/).

Add one app to your project and every request gives you:

- **A trace**, named after the URL pattern and linked to the caller's trace.
- **Metrics** for request duration and requests in progress.
- **A log event** for each unhandled exception and each rejected input.
- **The steps inside your API**: validation, your endpoint and serialization in
  Ninja; dispatch, authentication and rendering in DRF.

It does not record IP addresses, users, URLs, headers or request bodies, and has a
[privacy mode](https://django-api-opentelemetry.readthedocs.io/en/latest/privacy.html)
that leaves out exception messages too. A failure in telemetry never breaks a
request.

## Quick start

```bash
pip install "django-api-opentelemetry[otlp]"
```

```python
# settings.py
INSTALLED_APPS = [
    # ...
    "django_api_opentelemetry",
]
```

Then tell it where your collector is and start your server as usual:

```bash
export DJANGO_API_OTEL_AUTO_CONFIGURE=true
export OTEL_SERVICE_NAME=my-api
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

If you use an ASGI server, also wrap your application so that nothing is lost
when it stops:

```python
# asgi.py
from django.core.asgi import get_asgi_application
from django_api_opentelemetry import instrument_asgi

application = instrument_asgi(get_asgi_application())
```

## Documentation

- [Getting started](https://django-api-opentelemetry.readthedocs.io/en/latest/)
- [Configuration](https://django-api-opentelemetry.readthedocs.io/en/latest/configuration.html)
- [What gets recorded](https://django-api-opentelemetry.readthedocs.io/en/latest/telemetry.html)
- [Privacy and GDPR](https://django-api-opentelemetry.readthedocs.io/en/latest/privacy.html)
- [Running in production](https://django-api-opentelemetry.readthedocs.io/en/latest/production.html)

## Supported versions

| | Versions |
| --- | --- |
| Python | 3.12 – 3.14 |
| Django | 5.2 – 6.1 |
| OpenTelemetry | 1.44 or later |
| Django Ninja (optional) | 1.7 – 1.8 |
| Django REST framework (optional) | 3.16 – 3.18 |

## Contributing

Issues and pull requests are welcome. [AGENTS.md](https://github.com/minipps/django-api-opentelemetry/blob/main/AGENTS.md)
explains how the code is laid out and how to run the checks.

## License

[MIT](https://github.com/minipps/django-api-opentelemetry/blob/main/LICENSE)
