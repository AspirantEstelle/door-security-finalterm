import re
from pathlib import Path

from django.conf import settings

from django.http import FileResponse, HttpResponse, StreamingHttpResponse


MEDIA_FILES = {"thumbnail": "thumbnail.jpg", "clip": "clip.mp4"}


def event_directory(key):
    # Both components are server-validated identifiers, never upload filenames.
    return Path(settings.PRIVATE_MEDIA_ROOT) / "events" / str(key.owner_id) / str(key.event_id)


def discard_files(key):
    folder = event_directory(key)
    for name in MEDIA_FILES.values():
        (folder / name).unlink(missing_ok=True)
    if folder.is_dir():
        folder.rmdir()


def requested_range(header, size):
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()) or size == 0:
        raise ValueError
    first, last = match.groups()
    if first:
        start = int(first)
        end = min(int(last), size - 1) if last else size - 1
    else:
        start = max(0, size - int(last))
        end = size - 1
    if start > end:
        raise ValueError
    return start, end


class FileRange:
    """WSGI must write only this segment, even with its file wrapper enabled."""

    def __init__(self, stream, start, length):
        self.stream = stream
        self.stream.seek(start)
        self.length = length

    def __iter__(self):
        remaining = self.length
        while remaining:
            block = self.stream.read(min(64 * 1024, remaining))
            if not block:
                break
            remaining -= len(block)
            yield block

    def close(self):
        self.stream.close()


def serve_file(request, path, content_type):
    try:
        size = path.stat().st_size
        stream = path.open("rb") if request.method != "HEAD" else None
    except FileNotFoundError:
        return HttpResponse(status=404)

    range_header = request.headers.get("Range")
    if range_header:
        try:
            start, end = requested_range(range_header, size)
        except ValueError:
            if stream:
                stream.close()
            return HttpResponse(status=416, headers={"Content-Range": f"bytes */{size}"})
        length = end - start + 1
        response = (
            StreamingHttpResponse(FileRange(stream, start, length), status=206, content_type=content_type)
            if stream else HttpResponse(status=206, content_type=content_type)
        )
        response["Content-Range"] = f"bytes {start}-{end}/{size}"
    else:
        length = size
        response = FileResponse(stream, content_type=content_type) if stream else HttpResponse(content_type=content_type)
    response["Content-Length"] = str(length)
    response["Accept-Ranges"] = "bytes"
    return response
