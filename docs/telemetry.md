# What gets recorded

## Traces

Each request gets one span, named after its method and URL pattern, such as
`GET items/<int:pk>/`. If the caller sent a trace, the span becomes part of it.

Ninja and DRF requests also show their steps:

| Span | What it covers |
| --- | --- |
| `django_ninja.input_resolution` | Parsing and validating the input |
| `django_ninja.endpoint` | Your function |
| `django_ninja.serialization` | Turning the result into a response |
| `django_drf.dispatch` | The whole view, including the step below |
| `django_drf.initial` | Authentication, permissions and throttling |
| `django_drf.render` | Rendering the response |

A span is marked as failed when something unexpected goes wrong: an unhandled
exception or a 5xx response. A 404, a failed login or invalid input is not an
error.

The request span of a streaming response ends when the last chunk has been sent
or the client disconnects.

## Metrics

| Metric | What it measures |
| --- | --- |
| `http.server.request.duration` | How long requests take, in seconds, by method, URL pattern and status code |
| `http.server.active_requests` | How many requests are in progress |

## Log events

| Event | Level | When |
| --- | --- | --- |
| `http.server.request.exception` | Error | An unexpected exception, with its type, message and stack trace |
| `django_ninja.validation.failed` | Warning | Ninja rejected the input |
| `django_drf.validation.failed` | Warning | A DRF `ValidationError` was raised |

Validation events contain the number of errors and the URL pattern. Every event
is linked to the trace it belongs to, and is recorded even if that trace was not
sampled.

## Privacy

These are never recorded: URL paths, query strings, headers, cookies, request and
response bodies, users, IP addresses, and the input that failed validation.

**Exceptions are the one place to be careful.** Their messages and stack traces
are recorded as they are, so an exception that mentions an email address sends
that address to your backend. If that is a problem, remove it in your collector,
or turn log events off with `"logs": False`.

## What is not recorded

- WebSockets, Celery tasks and management commands.
- Your own `logging` calls.
- Database queries. Use an OpenTelemetry instrumentation for your database
  driver; its spans will appear inside the request.
- DRF views that check `serializer.is_valid()` and return a 400 themselves get a
  normal span, but no validation event.
