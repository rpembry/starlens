package com.embry.starlens;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.Dialog;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.os.SystemClock;
import android.text.format.DateFormat;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONException;
import java.io.IOException;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;
import static com.embry.starlens.Screen.*;
import com.embry.starlens.ReceiptStore.Entry;

/** A foreground-only overlay. Neither opening the list nor viewing photos stops CameraX. */
@SuppressLint("SetTextI18n")
final class ReplyPanel {
    private final Activity activity;
    private final CameraPanel camera;
    private final SharedPreferences prefs;
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private final ExecutorService images = Executors.newSingleThreadExecutor();
    private ReceiptStore store;
    private String pairing, signature;
    private List<Entry> entries = Collections.emptyList();
    private long lastSent, nextCheck;
    private boolean syncing, offline;
    private Dialog sheet, viewer;
    private LinearLayout rows;
    private TextView note;
    private volatile int request;

    ReplyPanel(Activity activity, CameraPanel camera) {
        this.activity = activity;
        this.camera = camera;
        prefs = Inbox.prefs(activity);
        camera.addOnLayoutChangeListener((v, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom) -> {
            if (sheet != null && bottom - top != oldBottom - oldTop)
                sheet.getWindow().setLayout(MATCH_PARENT, sheetHeight());
        });
    }

    void refresh() {
        String raw = prefs.getString("endpoint", null);
        long sent = prefs.getLong("sent", 0);
        if (!Objects.equals(pairing, raw)) {
            pairing = raw;
            try { store = raw == null ? null : new ReceiptStore(activity, raw); }
            catch (JSONException | IllegalArgumentException invalid) { store = null; }
            offline = false;
            nextCheck = 0;
        }
        if (lastSent != sent || nextCheck == 0) {
            lastSent = sent;
            reload();
            nextCheck = 0;
        }
        status();
        long now = SystemClock.elapsedRealtime();
        if (syncing || now < nextCheck) return;
        if (entries.isEmpty()) {
            nextCheck = Long.MAX_VALUE;
            return;
        }
        ReceiptStore current = store;
        List<Entry> batch = entries;
        syncing = true;
        nextCheck = now + (sheet != null || System.currentTimeMillis() - sent < 600000 ? 5000 : 30000);
        network.execute(() -> {
            boolean failed = false;
            try { current.sync(batch); }
            catch (IOException | JSONException | RuntimeException error) { failed = true; }
            boolean unavailable = failed;
            activity.runOnUiThread(() -> {
                syncing = false;
                if (current != store) return;
                offline = unavailable;
                reload();
                status();
            });
        });
    }

    private void reload() {
        entries = store == null ? Collections.emptyList() : store.load();
        if (sheet != null) populate();
    }

    private int unread(Entry entry) {
        int count = 0;
        for (String id : entry.replies) if (!prefs.contains("opened." + id)) count++;
        return count;
    }

    private String clock(long time) {
        return DateFormat.getTimeFormat(activity).format(new Date(time));
    }

    private void status() {
        String text = Inbox.status(activity);
        if (!entries.isEmpty() && entries.get(0).sent == lastSent && entries.get(0).seen > 0
                && text.startsWith("Sent")) text = "Read · " + clock(entries.get(0).seen);
        camera.queueStatus(text, Inbox.paired(activity));
        int count = 0;
        for (Entry entry : entries) count += unread(entry);
        camera.replyCount(count);
    }

    void pause() {
        request++;
        if (viewer != null) viewer.dismiss();
        if (sheet != null) sheet.dismiss();
        store = null;
        pairing = null;
        entries = Collections.emptyList();
        nextCheck = 0;
    }

    void close() {
        pause();
        network.shutdownNow();
        images.shutdownNow();
    }

    void open() {
        if (sheet != null) return;
        LinearLayout panel = panel();
        sheet = show(panel, false);
        sheet.setOnDismissListener(d -> { sheet = null; signature = null; });
        LinearLayout title = new LinearLayout(activity);
        title.addView(label("Receipts & replies", 21, WHITE), flex());
        title.addView(button("Done", v -> sheet.dismiss()));
        panel.addView(title);
        note = label("", 14, MUTED);
        note.setPadding(0, dp(4), 0, dp(14));
        panel.addView(note);
        ScrollView scroll = new ScrollView(activity);
        rows = new LinearLayout(activity);
        rows.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(rows);
        panel.addView(scroll, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1));
        nextCheck = 0;
        refresh();
    }

    private void populate() {
        note.setText(store == null ? "Pair in Settings to send photos and receive replies."
                : offline ? "Can’t refresh right now. Retrying…"
                : entries.isEmpty() ? "Receipts for new photos and videos will appear here until they expire."
                : "Read means an agent opened the photo or video.");
        StringBuilder state = new StringBuilder();
        for (Entry e : entries) state.append(e.id).append(e.seen).append(e.replies).append(unread(e));
        if (state.toString().equals(signature)) return;
        signature = state.toString();
        rows.removeAllViews();
        for (Entry e : entries) {
            LinearLayout card = new LinearLayout(activity);
            card.setBackground(rounded(PANEL, 16));
            card.setPadding(dp(14), dp(12), dp(12), dp(12));
            LinearLayout description = new LinearLayout(activity);
            description.setOrientation(LinearLayout.VERTICAL);
            String pattern = DateFormat.is24HourFormat(activity) ? "MMM d · HH:mm:ss" : "MMM d · h:mm:ss a";
            description.addView(label((e.video ? "Video" : "Photo") + " · "
                    + DateFormat.format(pattern, e.sent), 15, WHITE));
            TextView stateText = label(e.seen == 0 ? "Sent" : "Read · " + clock(e.seen),
                    14, e.seen == 0 ? MUTED : 0xFF86E7B9);
            stateText.setPadding(0, dp(4), 0, 0);
            description.addView(stateText);
            card.addView(description, flex());
            int count = e.replies.size();
            if (count > 0) {
                int unseen = unread(e);
                String text = unseen > 0 ? unseen + " new" : count + (count == 1 ? " reply" : " replies");
                TextView link = label(text + "  ›", 16, SKY);
                link.setPadding(dp(8), 0, 0, 0);
                card.addView(link, WRAP_CONTENT, MATCH_PARENT);
                card.setFocusable(true);
                card.setOnClickListener(v -> {
                    int first = 0;
                    while (first < count && prefs.contains("opened." + e.replies.get(first))) first++;
                    view(e, first == count ? 0 : first);
                });
            }
            LinearLayout.LayoutParams layout = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
            layout.bottomMargin = dp(8);
            rows.addView(card, layout);
        }
    }

    private void view(Entry entry, int index) {
        LinearLayout panel = panel();
        if (viewer == null) {
            viewer = show(panel, true);
            viewer.setOnDismissListener(d -> { viewer = null; request++; });
        } else viewer.setContentView(panel);
        LinearLayout top = new LinearLayout(activity);
        int count = entry.replies.size();
        top.addView(label("Reply " + (index + 1) + " of " + count, 20, WHITE), flex());
        top.addView(button("Done", v -> viewer.dismiss()));
        panel.addView(top);
        FrameLayout content = new FrameLayout(activity);
        ImageView photo = new ImageView(activity);
        photo.setScaleType(ImageView.ScaleType.FIT_CENTER);
        photo.setContentDescription("Photo reply " + (index + 1));
        content.addView(photo);
        TextView message = label("Loading…", 16, MUTED);
        message.setGravity(Gravity.CENTER);
        content.addView(message);
        panel.addView(content, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1));
        if (count > 1) {
            LinearLayout bar = new LinearLayout(activity);
            TextView prev = button("‹  Previous", v -> view(entry, index - 1));
            TextView next = button("Next  ›", v -> view(entry, index + 1));
            if (index == 0) prev.setVisibility(View.INVISIBLE);
            if (index == count - 1) next.setVisibility(View.INVISIBLE);
            bar.addView(prev, flex());
            bar.addView(next, flex());
            panel.addView(bar);
        }
        int ticket = ++request;
        String id = entry.replies.get(index);
        ReceiptStore current = store;
        images.execute(() -> {
            if (ticket != request) return;
            Bitmap bitmap = null;
            try { bitmap = current.photo(entry, id); }
            catch (IOException | JSONException | RuntimeException unavailable) { /* Offer retry. */ }
            Bitmap loaded = bitmap;
            activity.runOnUiThread(() -> {
                if (ticket != request || viewer == null || !viewer.isShowing() || current != store) return;
                if (loaded == null) {
                    message.setText("Photo unavailable · tap to retry");
                    message.setOnClickListener(v -> view(entry, index));
                    return;
                }
                message.setVisibility(View.GONE);
                photo.setImageBitmap(loaded);
                prefs.edit().putLong("opened." + id, entry.expires).apply();
                status();
                if (sheet != null) populate();
            });
        });
    }

    private int dp(int n) { return Math.round(n * activity.getResources().getDisplayMetrics().density); }

    private GradientDrawable rounded(int color, int radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setCornerRadius(dp(radius));
        bg.setColor(color);
        return bg;
    }

    private LinearLayout panel() {
        LinearLayout panel = new LinearLayout(activity);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackground(rounded(INK, 24));
        panel.setPadding(dp(18), dp(12), dp(18), dp(18));
        return panel;
    }

    private int sheetHeight() { return Math.round(camera.getHeight() * .68f); }

    private Dialog show(LinearLayout panel, boolean full) {
        Dialog dialog = new Dialog(activity);
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
        dialog.setContentView(panel);
        Window window = dialog.getWindow();
        window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
        window.setGravity(Gravity.BOTTOM);
        window.setDimAmount(.4f);
        dialog.show();
        window.setLayout(MATCH_PARENT, full ? MATCH_PARENT : sheetHeight());
        return dialog;
    }

    private LinearLayout.LayoutParams flex() {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1);
        p.gravity = Gravity.CENTER_VERTICAL;
        return p;
    }

    private TextView label(String text, int size, int color) {
        TextView v = new TextView(activity);
        v.setText(text);
        v.setTextColor(color);
        v.setTextSize(size);
        v.setGravity(Gravity.CENTER_VERTICAL);
        if (color != MUTED) v.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return v;
    }

    private TextView button(String text, View.OnClickListener click) {
        TextView v = label(text, 16, SKY);
        v.setMinHeight(dp(48));
        v.setGravity(Gravity.CENTER);
        v.setPadding(dp(12), 0, dp(12), 0);
        v.setFocusable(true);
        v.setOnClickListener(click);
        return v;
    }
}
