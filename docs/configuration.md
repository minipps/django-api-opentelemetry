# Configuration

Everything has a sensible default. To change something, add this to your
settings:

```python
# settings.py
DJANGO_API_OTEL = {
    "exclude": lambda request: request.path == "/health",
}
```

| Option | Default | What it does |
| --- | --- | --- |
| `tracing` | `True` | Record traces. |
| `metrics` | `True` | Record metrics. |
| `logs` | `True` | Record exceptions and validation failures. |
| `operation_spans` | `True` | Show the steps inside Ninja and DRF requests. |
| `http_instrumentation` | `True` | Record the HTTP request itself. Turn it off if another tool does that. |
| `privacy_mode` | `False` | Leave out exception messages, which can contain [personal data](privacy.md). |
| `exclude` | `None` | A function that takes a request and returns `True` to ignore it. |
| `auto_configure` | `False` | Send the data to the endpoint in your environment variables. |
| `tracer_provider` | `None` | Use this provider instead of the global one. |
| `meter_provider` | `None` | Use this provider instead of the global one. |
| `logger_provider` | `None` | Use this provider instead of the global one. |

Django refuses to start if an option is misspelled or has the wrong type.

`exclude` runs before all other middleware, so `request.user` and
`request.session` are not available in it.

## Environment variables

`DJANGO_API_OTEL_AUTO_CONFIGURE=true` does the same as the `auto_configure`
option. If both are set, the option wins.

With it turned on, the standard OpenTelemetry variables decide what is sent and
where:

| Variable | Example |
| --- | --- |
| `OTEL_SERVICE_NAME` | `my-api` |
| `OTEL_RESOURCE_ATTRIBUTES` | `deployment.environment.name=production` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4318` |
| `OTEL_EXPORTER_OTLP_HEADERS` | `authorization=Bearer%20my-token` |
| `OTEL_TRACES_EXPORTER`, `OTEL_METRICS_EXPORTER`, `OTEL_LOGS_EXPORTER` | `none` stops sending that kind of data |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | `parentbased_traceidratio` and `0.1` keep 10% of traces |

Nothing is sent unless an endpoint is set. Data is sent as OTLP over HTTP, which
is usually port 4318; gRPC is not supported. The OpenTelemetry documentation
lists [all the other variables](https://opentelemetry.io/docs/specs/otel/configuration/sdk-environment-variables/).

`OTEL_SDK_DISABLED=true` turns the whole package off, whatever your settings say.

## Upgrading from 0.2

`DJANGO_NINJA_OTEL` is now `DJANGO_API_OTEL`, and
`DJANGO_NINJA_OTEL_AUTO_CONFIGURE` is now `DJANGO_API_OTEL_AUTO_CONFIGURE`. The
old names still work, with a deprecation warning. If you set both, the new name
wins.
