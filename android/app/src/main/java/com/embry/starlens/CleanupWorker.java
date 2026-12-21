package com.embry.starlens;

import android.content.Context;
import androidx.work.Worker;
import androidx.work.WorkerParameters;
import java.io.File;
import java.util.HashSet;
import java.util.Set;
import org.json.JSONException;
import org.json.JSONObject;

public final class CleanupWorker extends Worker {
    public CleanupWorker(Context c, WorkerParameters params) { super(c, params); }

    @Override public Result doWork() {
        Context c = getApplicationContext();
        long now = System.currentTimeMillis();
        ReceiptStore.prune(c, now);
        Set<String> names = new HashSet<>();
        for (String id : Inbox.ids(c)) {
            try {
                JSONObject item = new JSONObject(Inbox.prefs(c).getString("item." + id, "{}"));
                String name = item.getString("name");
                names.add(name);
                if (now >= item.getLong("time") + item.getInt("days") * Inbox.DAY)
                    Inbox.forget(c, id, new File(Inbox.dir(c), name));
            } catch (JSONException ignored) { /* The upload may have just completed. */ }
        }
        File[] files = Inbox.dir(c).listFiles();
        if (files != null) for (File file : files) {
            // Remove stale partial copies left by interrupted recordings or imports.
            if (!names.contains(file.getName()) && now - file.lastModified() > Inbox.DAY) file.delete();
        }
        return Result.success();
    }
}
