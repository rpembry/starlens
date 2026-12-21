package com.embry.starlens;

import android.annotation.SuppressLint;
import android.content.Context;
import android.content.res.Configuration;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.camera.view.PreviewView;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** Shared phone and landscape viewfinder. The preview never overlaps the shutter. */
@SuppressLint({"SetTextI18n", "ViewConstructor"})
final class CameraPanel extends LinearLayout {
    private static final int INK = 0xFF090F18, PAPER = 0xFFEFF7FF, SKY = 0xFFA7DCFF;
    private static final int PANEL = 0xFF182432, SCRIM = 0xDD0A121D, RED = 0xFFFF635F;
    final PreviewView preview;
    final TextView status, photo, video, torch, off, flash, mic, library, replies, delay, retry;
    final ImageButton settings;
    final Shutter shutter;
    private final TextView info, hint, timer;
    private final View focus, blink;
    private final LinearLayout body, controls, lights;
    private final Runnable clearHint = () -> showHint(null);
    private boolean paired;

    CameraPanel(Context context) {
        super(context);
        setOrientation(VERTICAL);
        setBackgroundColor(INK);
        ViewCompat.setOnApplyWindowInsetsListener(this, (view, windowInsets) -> {
            Insets safe = windowInsets.getInsets(WindowInsetsCompat.Type.systemBars()
                    | WindowInsetsCompat.Type.displayCutout());
            setPadding(safe.left, safe.top, safe.right, safe.bottom);
            return windowInsets;
        });

        LinearLayout header = row();
        header.setPadding(dp(14), 0, dp(6), 0);
        TextView title = label("Starlens", 20);
        title.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        title.setCompoundDrawablesWithIntrinsicBounds(R.drawable.camera_mark, 0, 0, 0);
        title.setCompoundDrawablePadding(dp(9));
        header.addView(title, new LayoutParams(0, MATCH_PARENT, 1));
        status = button("");
        status.setMaxWidth(dp(160));
        status.setPadding(dp(12), 0, dp(12), 0);
        status.setBackground(pill(PANEL));
        header.addView(status, new LayoutParams(WRAP_CONTENT, dp(48)));
        settings = new ImageButton(context);
        settings.setImageResource(R.drawable.camera_settings);
        settings.setContentDescription("Settings");
        settings.setBackgroundResource(android.R.color.transparent);
        LayoutParams gear = new LayoutParams(dp(48), dp(48));
        gear.setMarginStart(dp(6));
        header.addView(settings, gear);
        addView(header, new LayoutParams(MATCH_PARENT, dp(62)));

        body = row();
        addView(body, new LayoutParams(MATCH_PARENT, 0, 1));
        FrameLayout finder = new FrameLayout(context);
        finder.setBackgroundColor(0xFF020407);
        preview = new PreviewView(context);
        preview.setImplementationMode(PreviewView.ImplementationMode.COMPATIBLE);
        preview.setScaleType(PreviewView.ScaleType.FIT_CENTER);
        finder.addView(preview, MATCH_PARENT, MATCH_PARENT);

        focus = new View(context);
        GradientDrawable ring = pill(0x15FFFFFF);
        ring.setStroke(dp(2), SKY);
        focus.setBackground(ring);
        focus.setAlpha(0f);
        finder.addView(focus, dp(64), dp(64));
        blink = new View(context);
        blink.setBackgroundColor(PAPER);
        blink.setAlpha(0f);
        finder.addView(blink, MATCH_PARENT, MATCH_PARENT);

        LinearLayout strip = row();
        lights = segments();
        torch = segment(lights, "Torch", 74);
        off = segment(lights, "Off", 58);
        flash = segment(lights, "Flash", 70);
        strip.addView(lights);
        mic = button("Mic off");
        LayoutParams micPosition = new LayoutParams(dp(84), dp(48));
        micPosition.setMarginStart(dp(8));
        strip.addView(mic, micPosition);
        delay = button("1 s");
        delay.setCompoundDrawablesWithIntrinsicBounds(R.drawable.camera_delay, 0, 0, 0);
        delay.setCompoundDrawablePadding(dp(4));
        delay.setPadding(dp(12), 0, dp(12), 0);
        LayoutParams delayPosition = new LayoutParams(WRAP_CONTENT, dp(48));
        delayPosition.setMarginStart(dp(8));
        strip.addView(delay, delayPosition);
        finder.addView(strip, overlay(Gravity.TOP | Gravity.CENTER_HORIZONTAL, 10));

        hint = badge();
        finder.addView(hint, overlay(Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL, 10));
        timer = badge();
        timer.setTextColor(0xFFFFA6A2);
        finder.addView(timer, overlay(Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL, 10));

        LinearLayout notice = row();
        notice.setOrientation(VERTICAL);
        info = label("Opening camera…", 16);
        info.setMaxLines(3);
        info.setPadding(dp(12), dp(12), dp(12), dp(12));
        notice.addView(info);
        retry = button("Retry");
        retry.setPadding(dp(20), 0, dp(20), 0);
        selected(retry, true);
        retry.setVisibility(GONE);
        notice.addView(retry, new LayoutParams(WRAP_CONTENT, dp(48)));
        finder.addView(notice, new FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT, Gravity.CENTER));
        body.addView(finder);

        controls = row();
        controls.setOrientation(VERTICAL);
        controls.setPadding(0, dp(12), 0, dp(12));
        LinearLayout modes = segments();
        modes.setBackground(pill(PANEL));
        photo = segment(modes, "Photo", 94);
        video = segment(modes, "Video", 94);
        controls.addView(modes, WRAP_CONTENT, WRAP_CONTENT);

        LinearLayout actions = row();
        actions.setPadding(0, dp(10), 0, 0);
        library = action(actions, "Library", R.drawable.camera_library);
        shutter = new Shutter(context);
        actions.addView(shutter, new LayoutParams(dp(88), dp(88)));
        replies = action(actions, "Replies", R.drawable.camera_replies);
        controls.addView(actions, new LayoutParams(MATCH_PARENT, WRAP_CONTENT));
        body.addView(controls);
        orient(getResources().getConfiguration());
    }

    @Override protected void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        orient(config);
    }

    private void orient(Configuration config) {
        boolean wide = config.orientation == Configuration.ORIENTATION_LANDSCAPE;
        body.setOrientation(wide ? HORIZONTAL : VERTICAL);
        body.getChildAt(0).setLayoutParams(wide
                ? new LayoutParams(0, MATCH_PARENT, 1) : new LayoutParams(MATCH_PARENT, 0, 1));
        controls.setLayoutParams(wide
                ? new LayoutParams(dp(250), MATCH_PARENT) : new LayoutParams(MATCH_PARENT, WRAP_CONTENT));
    }

    void queueStatus(String text, boolean paired) {
        if (!TextUtils.equals(status.getText(), text) || this.paired != paired) {
            status.setText(text);
            status.setTextColor(paired ? SKY : 0xFFFFD497);
            status.setContentDescription(paired ? "Read receipts and replies. " + text : text);
            this.paired = paired;
            showHint(null);
        }
    }

    void cameraState(String text, String action) {
        info.setText(text);
        info.setVisibility(text == null ? GONE : VISIBLE);
        retry.setText(action);
        retry.setVisibility(action == null ? GONE : VISIBLE);
    }

    void update(boolean movie, boolean sound, String light, boolean hasLight, boolean ready,
                boolean saving, boolean recording) {
        boolean busy = recording || saving;
        for (View v : new View[]{photo, video, mic, library, settings, status, retry, replies, delay}) {
            v.setEnabled(!busy);
            v.setAlpha(busy ? .5f : 1f);
        }
        selected(photo, !movie);
        selected(video, movie);
        lights.setVisibility(hasLight ? VISIBLE : GONE);
        lights.setAlpha(saving ? .5f : 1f);
        for (View v : new View[]{torch, off, flash}) v.setEnabled(!saving);
        flash.setVisibility(movie ? GONE : VISIBLE);
        selected(torch, light.equals("torch"));
        selected(flash, light.equals("flash"));
        selected(off, light.equals("off"));
        mic.setVisibility(movie ? VISIBLE : GONE);
        delay.setVisibility(movie ? GONE : VISIBLE);
        mic.setText(sound ? "Mic on" : "Mic off");
        selected(mic, sound);
        if (!sound) mic.setBackground(pill(SCRIM));
        shutter.video = movie;
        shutter.recording = recording;
        shutter.setEnabled(!saving && (ready || recording));
        shutter.setAlpha(shutter.isEnabled() ? 1f : .42f);
        shutter.setContentDescription(recording ? "Stop recording"
                : movie ? "Start video" : "Take photo");
        shutter.invalidate();
        timer.setVisibility(recording ? VISIBLE : GONE);
        if (!recording) showHint(null);
        else hint.setVisibility(GONE);
        setKeepScreenOn(recording);
    }

    void time(String value) {
        if (!TextUtils.equals(timer.getText(), value)) timer.setText(value);
    }

    void showHint(String text) {
        removeCallbacks(clearHint);
        if (text == null && !paired) text = "Pair in Settings to send queued captures";
        else if (text != null) postDelayed(clearHint, 1900);
        hint.setText(text);
        hint.setVisibility(text == null || timer.getVisibility() == VISIBLE ? GONE : VISIBLE);
    }

    void delayState(boolean enabled, boolean pending) {
        selected(delay, enabled);
        delay.getCompoundDrawables()[0].setTint(enabled ? INK : PAPER);
        if (!enabled) delay.setBackground(pill(SCRIM));
        delay.setContentDescription("One-second timer " + (enabled ? "on" : "off"));
        shutter.countdown = pending;
        shutter.invalidate();
        if (pending) {
            shutter.setEnabled(true);
            shutter.setAlpha(1);
            shutter.setContentDescription("Photo in one second. Tap to cancel");
        }
    }

    void replyCount(int count) {
        replies.setText(count > 0 ? "Replies · " + count : "Replies");
        replies.setTextColor(count > 0 ? SKY : PAPER);
        replies.setContentDescription(count > 0 ? count + " new photo replies" : "Receipts and replies");
    }

    void focus(float x, float y, int color, long duration) {
        focus.setX(x - focus.getWidth() / 2f);
        focus.setY(y - focus.getHeight() / 2f);
        ((GradientDrawable) focus.getBackground()).setStroke(dp(2), color);
        focus.animate().cancel();
        focus.setAlpha(1);
        focus.animate().alpha(0).setStartDelay(duration).setDuration(360).start();
    }

    void clearFocusIndicator() {
        focus.animate().cancel();
        focus.setAlpha(0f);
    }

    void snap() {
        blink.setAlpha(.7f);
        blink.animate().alpha(0).setDuration(150).start();
    }

    private FrameLayout.LayoutParams overlay(int gravity, int margin) {
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT, gravity);
        int gap = dp(margin);
        p.setMargins(gap, gap, gap, gap);
        return p;
    }

    private int dp(int value) {
        return Math.round(getResources().getDisplayMetrics().density * value);
    }

    private LinearLayout row() {
        LinearLayout layout = new LinearLayout(getContext());
        layout.setGravity(Gravity.CENTER);
        return layout;
    }

    private LinearLayout segments() {
        LinearLayout group = row();
        group.setPadding(dp(3), dp(3), dp(3), dp(3));
        group.setBackground(pill(SCRIM));
        return group;
    }

    private TextView label(String text, int size) {
        return style(new TextView(getContext()), text, size);
    }

    private TextView button(String text) {
        TextView v = new TextView(getContext());
        v.setAccessibilityDelegate(new View.AccessibilityDelegate() {
            @Override public void onInitializeAccessibilityNodeInfo(View host, android.view.accessibility.AccessibilityNodeInfo info) {
                super.onInitializeAccessibilityNodeInfo(host, info);
                info.setClassName(Button.class.getName());
            }
        });
        v.setFocusable(true);
        return style(v, text, 14);
    }

    private TextView style(TextView v, String text, int size) {
        v.setText(text);
        v.setTextColor(PAPER);
        v.setGravity(Gravity.CENTER);
        v.setMaxLines(1);
        v.setEllipsize(TextUtils.TruncateAt.END);
        v.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        v.setTextSize(size);
        return v;
    }

    private TextView badge() {
        TextView v = label("", 13);
        v.setBackground(pill(SCRIM));
        v.setPadding(dp(16), dp(10), dp(16), dp(10));
        v.setVisibility(GONE);
        return v;
    }

    private GradientDrawable pill(int color) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(64));
        return d;
    }

    private void selected(TextView v, boolean active) {
        v.setSelected(active);
        v.setTextColor(active ? INK : PAPER);
        v.setBackground(active ? pill(SKY) : null);
    }

    private TextView segment(LinearLayout parent, String text, int width) {
        TextView v = button(text);
        parent.addView(v, new LayoutParams(dp(width), dp(44)));
        return v;
    }

    private TextView action(LinearLayout parent, String text, int icon) {
        TextView v = button(text);
        v.setTextSize(13);
        v.setCompoundDrawablesWithIntrinsicBounds(0, icon, 0, 0);
        v.setCompoundDrawablePadding(dp(5));
        parent.addView(v, new LayoutParams(0, dp(78), 1));
        return v;
    }

    static final class Shutter extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private boolean video, recording, countdown;

        Shutter(Context context) {
            super(context);
            setFocusable(true);
        }

        @Override public CharSequence getAccessibilityClassName() { return Button.class.getName(); }

        @Override protected void drawableStateChanged() {
            super.drawableStateChanged();
            invalidate();
        }

        @Override protected void onDraw(Canvas canvas) {
            float x = getWidth() / 2f;
            float y = getHeight() / 2f;
            float r = Math.min(x, y);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(r * .067f);
            paint.setColor(video ? PAPER : SKY);
            canvas.drawCircle(x, y, r * .93f, paint);
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(video ? RED : PAPER);
            if (recording) {
                float side = r * .4f;
                canvas.drawRoundRect(x-side, y-side, x+side, y+side, r * .12f, r * .12f, paint);
            } else {
                canvas.drawCircle(x, y, r * (isPressed() ? .64f : .77f), paint);
                if (countdown) {
                    paint.setColor(INK);
                    paint.setTextAlign(Paint.Align.CENTER);
                    paint.setTextSize(r * .9f);
                    canvas.drawText("1", x, y - (paint.ascent() + paint.descent()) / 2f, paint);
                }
            }
        }
    }
}
