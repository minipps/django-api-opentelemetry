# Running in production

## Servers

The package works with Gunicorn, Uvicorn, Hypercorn, Daphne, Granian and uWSGI,
with any number of workers. Each worker starts sending data when it gets its
first request, so preloading your application is fine.

- **Uvicorn** needs [`instrument_asgi`](index.md#3-wrap-your-asgi-application).
  Without it, the last few seconds of data are lost each time it stops.
- **uWSGI** must allow threads, because data is sent from a background thread. If
  its startup log says that threads are disabled, set `enable-threads = true`.

When a server stops, the package waits up to five seconds to send what is left.
Make sure your platform gives it that long before killing the process.

If your server has its own way of shutting down, you can also send what is left
by hand:

```python
from django_api_opentelemetry import shutdown

shutdown()
```

## When the collector is down

Your site keeps working. Data is sent in the background, so requests do not wait
for it, and what cannot be delivered is eventually dropped.

## If you already use OpenTelemetry

Leave `auto_configure` off. The package uses the global providers you have set
up, whether you do that before or after Django starts. You can also pass them in
the [settings](configuration.md).

Providers that you create are yours to shut down. The package only stops what it
started itself.

### With opentelemetry-instrumentation-django

You can use both, for example by starting your site with
`opentelemetry-instrument`. The standard instrumentation then records the HTTP
request, and this package adds the Ninja and DRF steps and the log events to it.
There are no duplicates.

On an ASGI server, install `opentelemetry-instrumentation-asgi` too. Without it,
the standard instrumentation ignores ASGI requests.

If some other tool records HTTP requests, set `"http_instrumentation": False` to
avoid duplicates.

## Troubleshooting

**Nothing arrives.** Check that:

1. `DJANGO_NINJA_OTEL_AUTO_CONFIGURE` is `true` and `OTEL_EXPORTER_OTLP_ENDPOINT`
   is set in the environment of the server process.
2. The endpoint is the HTTP port, usually 4318. Port 4317 is for gRPC.
3. The server has had a request. Nothing is sent before that.
4. In Docker, the endpoint is the name of the collector's container.
   `localhost` is the container your site runs in.

**The log says "Cannot export".** The rest of the message says why. Usually the
`otlp` extra is missing.

**The log says "OpenTelemetry could not instrument Django Ninja"** (or Django
REST framework). You have a version that this package does not know yet. Requests
are still recorded, without the steps inside them. Please
[open an issue](https://github.com/minipps/django-api-opentelemetry/issues).

**Requests show up twice.** Two tools are recording them. Set
`"http_instrumentation": False`.
