package com.embry.starlens;

import android.content.Context;
import android.content.SharedPreferences;
import androidx.work.Worker;
import androidx.work.WorkerParameters;

import org.json.JSONException;
import org.json.JSONObject;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.OutputStream;
import javax.net.ssl.HttpsURLConnection;

public final class SendWorker extends Worker {
    private static final int PART = 8 * 1024 * 1024;

    public SendWorker(Context c, WorkerParameters p) { super(c,p); }

    private Result problem(SharedPreferences prefs, String id, String why, boolean retry) {
        if (prefs.contains("item." + id)) prefs.edit().putString("error." + id, why).apply();
        return retry ? Result.retry() : Result.failure();
    }

    @Override public Result doWork() {
        String id = getInputData().getString("id");
        Context c = getApplicationContext();
        SharedPreferences prefs = Inbox.prefs(c);
        String json = prefs.getString("item." + id, null);
        String pairing = prefs.getString("endpoint", null);
        if (json == null || pairing == null) return Result.success();
        String progress = "progress." + id;
        try {
            Endpoint endpoint = new Endpoint(pairing);
            JSONObject item = new JSONObject(json);
            File file = new File(Inbox.dir(c), item.getString("name"));
            long size = file.length();
            long captured = item.getLong("time");
            int days = item.getInt("days");
            if (size == 0 || System.currentTimeMillis() >= captured + days * Inbox.DAY) {
                Inbox.forget(c, id, file);
                return Result.success();
            }
            prefs.edit().remove("error." + id).apply();
            try (FileInputStream stream = new FileInputStream(file)) {
                long offset = prefs.getLong(progress, 0);
                stream.getChannel().position(offset);
                byte[] buffer = new byte[65536];
                while (offset < size) {
                    if (isStopped() || !prefs.contains("item." + id)
                            || !pairing.equals(prefs.getString("endpoint", null))) return Result.success();
                    boolean split = size > PART;
                    int count = (int)Math.min(size-offset, PART);
                    HttpsURLConnection req = endpoint.open((split ? "/v1/parts/" : "/v1/media/") + id);
                    try {
                        req.setRequestMethod("PUT");
                        req.setDoOutput(true);
                        req.setFixedLengthStreamingMode(count);
                        req.setRequestProperty("Content-Type", item.getString("type"));
                        req.setRequestProperty("X-Captured-At", Long.toString(captured));
                        req.setRequestProperty("X-Batch", item.getString("batch"));
                        req.setRequestProperty("X-Retention-Days", Integer.toString(days));
                        if (item.has("token")) req.setRequestProperty("X-Starlens-Return", item.getString("token"));
                        if (split) req.setRequestProperty("Content-Range",
                                "bytes " + offset + "-" + (offset + count - 1) + "/" + size);
                        try (OutputStream out = req.getOutputStream()) {
                            for (int left = count; left > 0;) {
                                if (isStopped()) throw new IOException("Stopped");
                                int n = stream.read(buffer, 0, Math.min(left, buffer.length));
                                if (n <= 0) throw new IOException("Interrupted read");
                                out.write(buffer, 0, n);
                                left -= n;
                            }
                        }
                        int status = req.getResponseCode();
                        if (status == 409 && offset > 0) {
                            prefs.edit().remove(progress).apply();
                            return Result.retry();
                        }
                        if (status == 401 || status == 403 || status / 100 == 3)
                            return problem(prefs, id, "Access denied. Check pairing.", false);
                        if (status / 100 != 2 || !"1".equals(req.getHeaderField("X-Starlens")))
                            return problem(prefs, id, "No receipt from server (" + status + ")",
                                    status >= 500 || status == 429 || status == 408);
                        offset += count;
                        if (offset < size) prefs.edit().putLong(progress, offset).apply();
                    } finally {
                        req.disconnect();
                    }
                }
            }
            Inbox.sent(c, id, file, item, endpoint);
            return Result.success();
        } catch (IOException e) {
            return problem(prefs, id, "Waiting for connection", true);
        } catch (JSONException | IllegalArgumentException e) {
            return problem(prefs, id, "Check pairing and try again", false);
        }
    }
}
