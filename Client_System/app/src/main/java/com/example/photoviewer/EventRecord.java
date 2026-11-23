package com.example.photoviewer;

import org.json.JSONException;
import org.json.JSONObject;

import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.Locale;
import java.util.UUID;

final class EventRecord {
    final UUID id;
    final String title, zone, thumbnailUrl, clipUrl;
    final Instant firstSeen;
    final long detectedMs, durationMs;

    EventRecord(JSONObject data) throws JSONException {
        id = UUID.fromString(data.getString("event_id"));
        title = data.getString("title");
        zone = data.getString("zone_name");
        firstSeen = Instant.parse(data.getString("first_detected_at"));
        detectedMs = data.getLong("detected_ms");
        durationMs = data.getLong("clip_duration_ms");
        thumbnailUrl = data.getString("thumbnail_url");
        clipUrl = data.getString("clip_url");
    }

    String summary() {
        DateTimeFormatter time = DateTimeFormatter.ofPattern("yyyy.MM.dd HH:mm:ss", Locale.KOREA)
                .withZone(ZoneId.systemDefault());
        return String.format(Locale.KOREA, "%s · %s\n감지 %s초  /  영상 %s초",
                time.format(firstSeen), zone, seconds(detectedMs), seconds(durationMs));
    }

    private static String seconds(long ms) {
        return java.math.BigDecimal.valueOf(ms, 3).stripTrailingZeros().toPlainString();
    }
}
