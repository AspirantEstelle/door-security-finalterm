package com.example.photoviewer;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/** One authenticated origin and account. This client has no persistent cache. */
final class FeedClient {
    static final class HttpError extends IOException {
        final int status;
        HttpError(int status) {
            super("HTTP " + status);
            this.status = status;
        }
    }

    final String username;
    final URI origin;
    private final String token;

    private FeedClient(URI origin, String username, String token) {
        this.origin = origin;
        this.username = username;
        this.token = token;
    }

    static URI serverAddress(String value) {
        URI uri = URI.create(value.trim());
        String host = uri.getHost();
        boolean loopback = "10.0.2.2".equals(host) || "127.0.0.1".equals(host) || "localhost".equals(host);
        if (host == null || uri.getRawUserInfo() != null || uri.getRawQuery() != null || uri.getRawFragment() != null
                || !(uri.getPath().isEmpty() || uri.getPath().equals("/"))
                || !("https".equalsIgnoreCase(uri.getScheme()) || (loopback && "http".equalsIgnoreCase(uri.getScheme())))) {
            throw new IllegalArgumentException("서버의 HTTPS 주소를 입력해 주세요.");
        }
        return uri.resolve("/");
    }

    static FeedClient login(URI origin, String username, String password) throws IOException, JSONException {
        byte[] credentials = new JSONObject().put("username", username).put("password", password)
                .toString().getBytes(StandardCharsets.UTF_8);
        HttpURLConnection connection = open(origin.resolve("/api-token-auth/"), "application/json");
        try {
            connection.setRequestMethod("POST");
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            connection.setFixedLengthStreamingMode(credentials.length);
            try (OutputStream stream = connection.getOutputStream()) {
                stream.write(credentials);
            }
            String token = new JSONObject(new String(read(connection, 16 * 1024), StandardCharsets.UTF_8)).getString("token");
            if (token.isEmpty()) throw new JSONException("빈 인증 토큰");
            return new FeedClient(origin, username, token);
        } finally {
            connection.disconnect();
        }
    }

    List<EventRecord> list(boolean longOnly) throws IOException, JSONException {
        String path = "/api/events/" + (longOnly ? "?min_detected_seconds=10" : "");
        JSONArray data = new JSONArray(new String(get(path, "application/json", 8 << 20), StandardCharsets.UTF_8));
        List<EventRecord> events = new ArrayList<>(data.length());
        for (int i = 0; i < data.length(); i++) events.add(new EventRecord(data.getJSONObject(i)));
        return events;
    }

    EventRecord detail(UUID id) throws IOException, JSONException {
        byte[] body = get("/api/events/" + id + "/", "application/json", 64 << 10);
        EventRecord event = new EventRecord(new JSONObject(new String(body, StandardCharsets.UTF_8)));
        if (!id.equals(event.id)) throw new JSONException("선택한 사건과 응답이 일치하지 않습니다.");
        return event;
    }

    Bitmap thumbnail(EventRecord event, int maxDimension) throws IOException {
        byte[] bytes = get(event.thumbnailUrl, "image/jpeg", 8 << 20);
        BitmapFactory.Options size = new BitmapFactory.Options();
        size.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(bytes, 0, bytes.length, size);
        if (size.outWidth < 1 || size.outHeight < 1) throw new IOException("잘못된 대표 사진");
        size.inSampleSize = 1;
        while (Math.max(size.outWidth, size.outHeight) / size.inSampleSize > maxDimension) size.inSampleSize *= 2;
        size.inJustDecodeBounds = false;
        Bitmap image = BitmapFactory.decodeByteArray(bytes, 0, bytes.length, size);
        if (image == null) throw new IOException("대표 사진을 열 수 없습니다.");
        return image;
    }

    URI mediaUrl(String path) throws IOException {
        URI result = origin.resolve(path);
        if (result.getRawUserInfo() != null || !origin.resolve("/").equals(result.resolve("/"))) {
            throw new IOException("서버와 미디어 주소가 일치하지 않습니다.");
        }
        return result;
    }

    Map<String, String> playbackHeaders() {
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put("Authorization", "Token " + token);
        headers.put("Cache-Control", "no-store");
        headers.put("android-allow-cross-domain-redirect", "0");
        return headers;
    }

    // MediaPlayer reports many HTTP, network and codec failures as the same error.
    void checkClip(String path) throws IOException {
        HttpURLConnection connection = open(mediaUrl(path), "video/mp4");
        try {
            connection.setRequestProperty("Authorization", "Token " + token);
            connection.setRequestProperty("Range", "bytes=0-0");
            int code = connection.getResponseCode();
            if (code != 200 && code != 206) throw new HttpError(code);
        } finally {
            connection.disconnect();
        }
    }

    private byte[] get(String path, String accept, int limit) throws IOException {
        HttpURLConnection connection = open(mediaUrl(path), accept);
        try {
            connection.setRequestProperty("Authorization", "Token " + token);
            return read(connection, limit);
        } finally {
            connection.disconnect();
        }
    }

    private static HttpURLConnection open(URI url, String accept) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) url.toURL().openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(10000);
        connection.setReadTimeout(20000);
        connection.setUseCaches(false);
        connection.setRequestProperty("Accept", accept);
        connection.setRequestProperty("Cache-Control", "no-store");
        return connection;
    }

    private static byte[] read(HttpURLConnection connection, int limit) throws IOException {
        int code = connection.getResponseCode();
        if (code != 200) throw new HttpError(code);
        try (InputStream stream = connection.getInputStream(); ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int count;
            while ((count = stream.read(buffer)) != -1) {
                if (count > limit - out.size()) throw new IOException("응답 크기가 너무 큽니다.");
                out.write(buffer, 0, count);
            }
            return out.toByteArray();
        }
    }
}
