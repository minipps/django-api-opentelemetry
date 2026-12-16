# Privacy and GDPR

## What is recorded about a request

The HTTP method, the URL pattern, the status code, how long it took, and the
names of your views. If the caller sent trace headers (`traceparent` and
`tracestate`), the trace ID and vendor data in them are kept, so that your traces
connect. The standard [forbids](https://www.w3.org/TR/trace-context/#privacy-considerations)
putting personal data in them.

IP addresses, users, cookies, other headers, URL paths, query strings, request
and response bodies, and input that failed validation are never recorded.

## Privacy mode

Exceptions are the one place where personal data can slip through. Their messages
often quote it: a database error may contain the email address that was already
taken. Turn on privacy mode to leave them out:

```python
# settings.py
DJANGO_API_OTEL = {
    "privacy_mode": True,
}
```

You still see the type of each exception and the code it came from. Two details
are lost:

- If one exception caused another, only the last one is shown.
- Made-up HTTP methods are recorded as `_OTHER`, without the name the client sent.

## Does this make my site GDPR compliant?

No package can do that by itself, because GDPR is about how your organisation
handles personal data. What this package can do is not collect any. With privacy
mode on, nothing it records names or describes a person.

That leaves a few things for you to check:

- **Other instrumentations.** Privacy mode does not change what they record.
  `opentelemetry-instrumentation-django`, for example, records the IP address, the
  browser and the full URL of each request.
- **Your own spans, attributes and logs.**
- **Trace IDs.** They are random, but they can connect a request to other records
  that do contain personal data, such as your access logs.
- **Your backend.** Where the data is stored, who can see it, how long it is kept,
  and whether you have an agreement with the company that runs it.

This is not legal advice. If you are unsure, ask your data protection officer.
