"""Length-delimited multipart body for requests; clips stream from disk in chunks."""
import os
import uuid


class EventForm:
    def __init__(self, fields, thumbnail, clip):
        boundary = uuid.uuid4().hex
        self.content_type = f"multipart/form-data; boundary={boundary}"
        self.parts = []
        for name, value in fields.items():
            header = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            self.parts.append((header + str(value) + "\r\n").encode("utf-8"))
        for name, filename, mime, stream in (
                ("thumbnail", "thumbnail.jpg", "image/jpeg", thumbnail),
                ("clip", "clip.mp4", "video/mp4", clip)):
            header = (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                      f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n')
            self.parts.extend([header.encode("ascii"), stream, b"\r\n"])
        self.parts.append(f"--{boundary}--\r\n".encode("ascii"))

    def __len__(self):
        return sum(len(part) if isinstance(part, bytes) else os.fstat(part.fileno()).st_size
                   for part in self.parts)

    def __iter__(self):
        for part in self.parts:
            if isinstance(part, bytes):
                yield part
            else:
                while chunk := part.read(65536):
                    yield chunk
