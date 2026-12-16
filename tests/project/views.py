from __future__ import annotations

import io

from django.http import FileResponse, HttpRequest, HttpResponse


async def async_success(request: HttpRequest) -> HttpResponse:
    return HttpResponse(b"async-ok")


def sync_error(request: HttpRequest) -> HttpResponse:
    raise RuntimeError("sync view failure")


async def async_error(request: HttpRequest) -> HttpResponse:
    raise RuntimeError("async view failure")


def status_500(request: HttpRequest) -> HttpResponse:
    return HttpResponse(b"plain-500", status=500)


def file_response(request: HttpRequest) -> FileResponse:
    return FileResponse(io.BytesIO(b"file-ok\n"), filename="file-ok.txt")
