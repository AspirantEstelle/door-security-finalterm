"""Live Service API verification helper (2-1 auth, 2-4 list/JPEG/Range, F3 filter).

Required environment variables (never hardcode credentials in source):
  PHOTOBLOG_SERVER   (e.g. https://gyusik.pythonanywhere.com)
  PHOTOBLOG_USERNAME (e.g. doorviewer)
  PHOTOBLOG_PASSWORD
"""

import json
import os
import sys
import urllib.error
import urllib.request


def request(url, *, method="GET", headers=None, data=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def main():
    base = os.environ.get("PHOTOBLOG_SERVER", "https://gyusik.pythonanywhere.com").rstrip("/")
    username = os.environ.get("PHOTOBLOG_USERNAME", "").strip()
    password = os.environ.get("PHOTOBLOG_PASSWORD", "")
    if not username or not password:
        print("Set PHOTOBLOG_USERNAME and PHOTOBLOG_PASSWORD environment variables first.", file=sys.stderr)
        sys.exit(2)

    st, _, body = request(f"{base}/api/events/")
    print(f"[2-1 미인증 요청] GET /api/events/ -> HTTP {st} {body.decode('utf-8', 'replace')}")

    payload = json.dumps({"username": username, "password": password}).encode("utf-8")
    st, _, body = request(
        f"{base}/api-token-auth/",
        method="POST",
        headers={"Content-Type": "application/json"},
        data=payload,
    )
    if st != 200:
        print(f"[2-1 토큰 발급] POST /api-token-auth/ -> HTTP {st}", file=sys.stderr)
        sys.exit(1)
    token = json.loads(body)["token"]
    print(f"[2-1 토큰 발급]   POST /api-token-auth/ (user={username}) -> HTTP {st} (token=***hidden***)")
    auth = {"Authorization": f"Token {token}"}

    st, _, body = request(f"{base}/api/events/", headers=auth)
    items = json.loads(body) if st == 200 else []
    print(f"[2-4 전체 목록]   GET /api/events/ -> HTTP {st} ({len(items)}건)")
    for item in items[:4]:
        print(
            f"  - {item['title']} | detected={item['detected_ms']}ms | "
            f"clip={item['clip_duration_ms']}ms | {item['first_detected_at']}"
        )

    st, _, body = request(f"{base}/api/events/?min_detected_seconds=10", headers=auth)
    long_items = json.loads(body) if st == 200 else []
    print(
        f"[F3  10초 필터]   GET /api/events/?min_detected_seconds=10 -> "
        f"HTTP {st} ({len(long_items)}건: {[x['title'] for x in long_items]})"
    )

    if items:
        eid = items[0]["event_id"]
        st, hdr, data = request(f"{base}/api/events/{eid}/thumbnail/", headers=auth)
        print(f"[2-4 개별 JPEG]   GET /api/events/{eid}/thumbnail/ -> HTTP {st} ({hdr.get('Content-Type')}, {len(data)} bytes)")

        st, hdr, _ = request(f"{base}/api/events/{eid}/clip/", headers={**auth, "Range": "bytes=0-63"})
        print(
            f"[F2  MP4 Range]   GET /api/events/{eid}/clip/ -> HTTP {st} "
            f"({hdr.get('Content-Range')}, Cache-Control={hdr.get('Cache-Control')})"
        )


if __name__ == "__main__":
    main()
