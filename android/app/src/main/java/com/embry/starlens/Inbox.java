package com.embry.starlens;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.text.format.DateFormat;
import android.widget.Toast;

import androidx.work.Constraints;
import androidx.work.Data;
import androidx.work.ExistingPeriodicWorkPolicy;
import androidx.work.ExistingWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.OneTimeWorkRequest;
import androidx.work.PeriodicWorkRequest;
import androidx.work.WorkManager;

import org.json.JSONException;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

public final class Inbox {
    static final long DAY = TimeUnit.DAYS.toMillis(1);
    private static final ExecutorService copies = Executors.newSingleThreadExecutor();
    private static volatile int importing;
    private static String batch;
    private static long batchTime;

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("inbox", Context.MODE_PRIVATE);
    }

    static File dir(Context c) {
        File folder = new File(c.getNoBackupFilesDir(), "outbox");
        if (!folder.isDirectory()) folder.mkdirs();
        return folder;
    }

    public static File newCapture(Context c, boolean video) throws IOException {
        if (!dir(c).isDirectory()) throw new IOException("Unable to open outbox");
        return new File(dir(c), UUID.randomUUID() + (video ? ".mp4" : ".jpg"));
    }

    static List<String> ids(Context c) {
        List<String> ids = new ArrayList<>();
        for (String k : prefs(c).getAll().keySet()) if (k.startsWith("item.")) ids.add(k.substring(5));
        return ids;
    }

    static synchronized void enqueue(Context c, File file, String mime) {
        String id = file.getName().substring(0, 36);
        long now = System.currentTimeMillis();
        if (batch == null || now - batchTime > 300000L) batch = UUID.randomUUID().toString();
        batchTime = now;
        try {
            JSONObject item = new JSONObject().put("name", file.getName()).put("type", mime)
                    .put("batch", batch).put("time", now).put("days", days(c))
                    .put("token", ReceiptStore.newToken());
            prefs(c).edit().putString("item." + id, item.toString()).apply();
        } catch (JSONException impossible) { throw new IllegalStateException(impossible); }
        schedule(c, id, false);
    }

    public static void submit(Context c, File file) {
        enqueue(c.getApplicationContext(), file,
                file.getName().endsWith(".mp4") ? "video/mp4" : "image/jpeg");
    }

    public static void importMedia(Context activity, List<Uri> uris) {
        Context c = activity.getApplicationContext();
        for (Uri uri : uris) {
            importing++;
            copies.execute(() -> {
                File target = new File(dir(c), UUID.randomUUID() + ".import");
                try {
                    String type = c.getContentResolver().getType(uri);
                    if (type == null || !(type.startsWith("image/") || type.startsWith("video/")))
                        throw new IOException("Unsupported format");
                    try (InputStream in = c.getContentResolver().openInputStream(uri);
                         FileOutputStream out = new FileOutputStream(target)) {
                        if (in == null) throw new IOException("Unavailable selection");
                        byte[] buf = new byte[65536];
                        for (int n; (n = in.read(buf)) != -1;) out.write(buf, 0, n);
                    }
                    if (target.length() == 0) throw new IOException("Empty selection");
                    enqueue(c, target, type);
                } catch (IOException | RuntimeException e) {
                    target.delete();
                    new Handler(Looper.getMainLooper()).post(() -> Toast.makeText(c,
                            "Couldn't copy a selection. Pick it again when available.", Toast.LENGTH_LONG).show());
                } finally {
                    new Handler(Looper.getMainLooper()).post(() -> importing--);
                }
            });
        }
    }

    static void schedule(Context c, String id, boolean retry) {
        if (!paired(c)) return;
        OneTimeWorkRequest task = new OneTimeWorkRequest.Builder(SendWorker.class)
                .setInputData(new Data.Builder().putString("id", id).build())
                .setConstraints(new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build();
        WorkManager.getInstance(c).enqueueUniqueWork("send." + id,
                retry ? ExistingWorkPolicy.REPLACE : ExistingWorkPolicy.KEEP, task);
    }

    static void resume(Context c, boolean retry) {
        for (String id : ids(c)) schedule(c, id, retry);
    }

    static void init(Context c) {
        WorkManager.getInstance(c).enqueueUniquePeriodicWork("outbox-cleanup",
                ExistingPeriodicWorkPolicy.KEEP, new PeriodicWorkRequest.Builder(
                        CleanupWorker.class, 1, TimeUnit.HOURS).build());
        resume(c, false);
    }

    static int days(Context c) { return prefs(c).getInt("days", 3); }
    public static boolean paired(Context c) { return prefs(c).contains("endpoint"); }
    public static String defaultLight(Context c) { return prefs(c).getString("light", "torch"); }
    public static void openSettings(Activity a) { a.startActivity(new Intent(a, SettingsActivity.class)); }

    public static String status(Context c) {
        int count = ids(c).size();
        if (importing > 0) return "Copying " + importing;
        if (!paired(c)) return count == 0 ? "Pair device" : "Pair · " + count + " queued";
        if (count > 0) return count + " queued";
        long sent = prefs(c).getLong("sent", 0);
        if (sent == 0) return "Ready";
        return "Sent · " + DateFormat.getTimeFormat(c).format(new Date(sent));
    }

    private static SharedPreferences.Editor removeItem(Context c, String id) {
        return prefs(c).edit().remove("item." + id).remove("progress." + id)
                .remove("error." + id);
    }

    static synchronized void forget(Context c, String id, File file) {
        if (removeItem(c, id).commit()) file.delete();
    }

    static synchronized void sent(Context c, String id, File file, JSONObject item, Endpoint endpoint)
            throws JSONException {
        if (!prefs(c).contains("item." + id)) return;
        long now = System.currentTimeMillis();
        SharedPreferences.Editor e = removeItem(c, id).putLong("sent", now);
        ReceiptStore.remember(e, endpoint, id, item, now);
        if (e.commit()) file.delete();
    }
}
