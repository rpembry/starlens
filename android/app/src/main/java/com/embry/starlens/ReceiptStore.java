package com.embry.starlens;

import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import javax.net.ssl.HttpsURLConnection;

/** Only return keys and timestamps survive upload. Reply images stay in memory. */
final class ReceiptStore {
    private static final String PREFIX = "receipt.";
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final String HEX = "0123456789abcdef";

    static String newToken() {
        byte[] bytes = new byte[32];
        RANDOM.nextBytes(bytes);
        StringBuilder token = new StringBuilder(64);
        for (byte b : bytes) token.append(HEX.charAt((b & 255) >> 4)).append(HEX.charAt(b & 15));
        return token.toString();
    }

    static void remember(SharedPreferences.Editor editor, Endpoint endpoint, String id,
                         JSONObject item, long now) throws JSONException {
        // Uploads already queued by an earlier app have no return key.
        if (!item.has("token")) return;
        JSONObject data = new JSONObject().put("origin", endpoint.origin).put("id", id)
                .put("token", item.getString("token")).put("sent", now)
                .put("video", item.getString("type").startsWith("video/"))
                .put("expires", now + item.getInt("days") * Inbox.DAY);
        editor.putString(PREFIX + id, data.toString());
    }

    static void prune(Context c, long now) {
        SharedPreferences prefs = Inbox.prefs(c);
        SharedPreferences.Editor edit = prefs.edit();
        for (Map.Entry<String, ?> pair : prefs.getAll().entrySet()) {
            String key = pair.getKey();
            if (key.startsWith("opened.") && (long)pair.getValue() <= now) edit.remove(key);
            if (key.startsWith(PREFIX)) {
                try {
                    if (new JSONObject((String)pair.getValue()).getLong("expires") <= now) edit.remove(key);
                } catch (JSONException invalid) { edit.remove(key); }
            }
        }
        edit.apply();
    }

    static final class Entry {
        final JSONObject data;
        final String id;
        final long sent, expires, seen;
        final boolean video;
        final List<String> replies = new ArrayList<>();

        Entry(JSONObject data, long now) throws JSONException {
            this.data = data;
            id = validId(data);
            sent = data.getLong("sent");
            expires = data.getLong("expires");
            video = data.getBoolean("video");
            JSONObject result = data.optJSONObject("result");
            seen = result == null || result.isNull("seen_at") ? 0 : millis(result, "seen_at");
            if (result == null) return;
            JSONArray photos = result.getJSONArray("replies");
            for (int i = 0; i < photos.length(); i++) {
                JSONObject photo = photos.getJSONObject(i);
                if (millis(photo, "expires_at") > now) replies.add(validId(photo));
            }
        }

        private static String validId(JSONObject data) throws JSONException {
            String id = data.getString("id");
            if (!UUID.fromString(id).toString().equals(id)) throw new JSONException("Invalid ID");
            return id;
        }
    }

    private static long millis(JSONObject value, String field) throws JSONException {
        return Instant.parse(value.getString(field)).toEpochMilli();
    }

    private final SharedPreferences prefs;
    private final Endpoint endpoint;

    ReceiptStore(Context c, String pairing) throws JSONException {
        prefs = Inbox.prefs(c);
        endpoint = new Endpoint(pairing);
    }

    List<Entry> load() {
        long now = System.currentTimeMillis();
        List<Entry> entries = new ArrayList<>();
        for (Map.Entry<String, ?> pair : prefs.getAll().entrySet()) {
            if (!pair.getKey().startsWith(PREFIX)) continue;
            try {
                JSONObject data = new JSONObject((String)pair.getValue());
                if (endpoint.origin.equals(data.getString("origin")) && data.getLong("expires") > now)
                    entries.add(new Entry(data, now));
            } catch (JSONException | RuntimeException invalid) { /* Skip malformed records. */ }
        }
        entries.sort(Comparator.comparingLong((Entry e) -> e.sent).reversed());
        return entries;
    }

    private static InputStream response(HttpsURLConnection connection) throws IOException {
        if (connection.getResponseCode() != 200 || !"1".equals(connection.getHeaderField("X-Starlens")))
            throw new IOException("No receipt response");
        return connection.getInputStream();
    }

    void sync(List<Entry> entries) throws JSONException, IOException {
        JSONArray items = new JSONArray();
        for (Entry entry : entries) {
            items.put(new JSONObject().put("id", entry.id).put("token", entry.data.getString("token")));
        }
        byte[] body = new JSONObject().put("items", items).toString().getBytes(StandardCharsets.UTF_8);
        HttpsURLConnection req = endpoint.open("/v1/receipts");
        StringBuilder text = new StringBuilder();
        try {
            req.setReadTimeout(12000);
            req.setRequestMethod("POST");
            req.setRequestProperty("Content-Type", "application/json");
            req.setDoOutput(true);
            req.setFixedLengthStreamingMode(body.length);
            try (OutputStream out = req.getOutputStream()) { out.write(body); }
            try (InputStreamReader in = new InputStreamReader(response(req), StandardCharsets.UTF_8)) {
                char[] buffer = new char[4096];
                for (int n; (n = in.read(buffer)) != -1;) text.append(buffer, 0, n);
            }
        } finally { req.disconnect(); }

        JSONArray results = new JSONObject(text.toString()).getJSONArray("items");
        Map<String, JSONObject> byId = new HashMap<>();
        for (int i = 0; i < results.length(); i++) {
            JSONObject result = results.getJSONObject(i);
            byId.put(result.getString("id"), result);
        }
        SharedPreferences.Editor edit = prefs.edit();
        for (Entry entry : entries) {
            String key = PREFIX + entry.id;
            JSONObject result = byId.get(entry.id);
            if (result == null) {
                edit.remove(key); // Expired or deleted on the server.
            } else {
                JSONObject updated = new JSONObject(entry.data.toString()).put("result", result)
                        .put("expires", millis(result, "expires_at"));
                new Entry(updated, System.currentTimeMillis()); // Validate before saving.
                String value = updated.toString();
                if (!value.equals(prefs.getString(key, null))) edit.putString(key, value);
            }
        }
        edit.apply();
    }

    Bitmap photo(Entry parent, String id) throws JSONException, IOException {
        if (!endpoint.origin.equals(parent.data.getString("origin")) || !parent.replies.contains(id))
            throw new IOException("Reply unavailable");
        HttpsURLConnection req = endpoint.open("/v1/replies/" + parent.id + "/" + id + "?max_edge=2048");
        try {
            req.setReadTimeout(12000);
            req.setRequestProperty("X-Starlens-Return", parent.data.getString("token"));
            try (InputStream in = response(req)) {
                Bitmap image = BitmapFactory.decodeStream(in);
                if (image == null) throw new IOException("Preview unavailable");
                return image;
            }
        } finally { req.disconnect(); }
    }
}
