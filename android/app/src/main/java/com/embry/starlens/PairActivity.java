package com.embry.starlens;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Size;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.io.InputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.camera.core.Camera;
import androidx.camera.core.CameraSelector;
import androidx.camera.core.FocusMeteringAction;
import androidx.camera.core.ImageAnalysis;
import androidx.camera.core.ImageProxy;
import androidx.camera.core.MeteringPoint;
import androidx.camera.core.Preview;
import androidx.camera.core.resolutionselector.ResolutionSelector;
import androidx.camera.core.resolutionselector.ResolutionStrategy;
import androidx.camera.lifecycle.ProcessCameraProvider;
import androidx.camera.view.PreviewView;
import androidx.core.content.ContextCompat;

import com.google.common.util.concurrent.ListenableFuture;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

@SuppressLint("SetTextI18n")
public final class PairActivity extends Screen {
    private final ExecutorService verifier = Executors.newSingleThreadExecutor();
    private PreviewView view;
    private TextView message, retry;
    private ProcessCameraProvider provider;
    private Camera camera;
    private Preview preview;
    private ImageAnalysis analysis;
    private ExecutorService worker;
    private PairCodeReader reader;
    private boolean resumed, scanning = true;
    private Uri pairingFile;
    private int session;
    private long lastFrame, firstFrame;

    private final ActivityResultLauncher<String> permission = registerForActivityResult(
            new ActivityResultContracts.RequestPermission(), granted -> {
                if (!granted) denied();
                else if (resumed) start();
            });

    private final Runnable checkFrames = new Runnable() {
        @Override public void run() {
            long now = SystemClock.elapsedRealtime();
            if (now - lastFrame >= 5000) {
                message.setText("No camera frames. Check camera access or close other camera apps, then retry.");
            } else if (firstFrame != 0 && now - firstFrame > 6000) {
                message.setText("Move closer and tap the code to focus. Keep its white border in view.");
            }
            view.postDelayed(this, 2500);
        }
    };

    @SuppressLint("ClickableViewAccessibility")
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        pairingFile = getIntent().getData();
        if (pairingFile != null) {
            scanning = false;
            heading("Import pairing file", "Settings");
            note("Use only the private phone file you downloaded from your own Starlens site. Check the inbox address before connecting.");
            message = label("Reading file…", 16, SKY, true);
            add(message, 18);
            retry = button("Back to Settings", false, v -> finish());
            add(retry, 14);
            verifier.execute(this::readFile);
            return;
        }
        heading("Scan pairing code", "Settings");
        note("On another screen, open Set up in Starlens and show the private Android pairing code.");
        view = new PreviewView(this);
        view.setImplementationMode(PreviewView.ImplementationMode.COMPATIBLE);
        view.setScaleType(PreviewView.ScaleType.FILL_CENTER);
        FrameLayout finder = new FrameLayout(this);
        finder.setBackgroundColor(0xff020407);
        finder.addView(view, -1, -1);
        View focus = new View(this);
        GradientDrawable ring = pill(0x15ffffff);
        ring.setStroke(dp(2), SKY);
        focus.setBackground(ring);
        focus.setAlpha(0);
        finder.addView(focus, dp(64), dp(64));
        view.setOnTouchListener((v, event) -> {
            if (event.getActionMasked() == MotionEvent.ACTION_UP && camera != null) {
                float x = event.getX(), y = event.getY();
                MeteringPoint point = view.getMeteringPointFactory().createPoint(x, y);
                camera.getCameraControl().startFocusAndMetering(new FocusMeteringAction.Builder(point)
                        .setAutoCancelDuration(3, TimeUnit.SECONDS).build());
                focus.setX(x - dp(32));
                focus.setY(y - dp(32));
                focus.animate().cancel();
                focus.setAlpha(1);
                focus.animate().alpha(0).setStartDelay(600).setDuration(300).start();
            }
            return true;
        });
        add(finder, 16);
        finder.getLayoutParams().height = dp(Math.min(370,
                Math.max(215, getResources().getConfiguration().screenHeightDp * .46f)));
        message = label("Opening camera…", 16, SKY, true);
        add(message, 14);
        retry = button("Restart camera", false, v -> {
            if (allowed()) {
                scanning = true;
                start();
            } else if (shouldShowRequestPermissionRationale(Manifest.permission.CAMERA)) {
                permission.launch(Manifest.permission.CAMERA);
            } else {
                startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:" + getPackageName())));
            }
        });
        add(retry, 14);
        note("Keep the code private. It gives access to upload to your inbox.");
        if (!allowed() && state == null) permission.launch(Manifest.permission.CAMERA);
    }

    private void readFile() {
        try (InputStream in = getContentResolver().openInputStream(pairingFile)) {
            if (in == null) throw new IOException();
            // A phone file is a single small QR payload. Never load a large, unrelated
            // document into memory if the user selects one by mistake.
            byte[] data = new byte[16384];
            int length = 0;
            while (length < data.length) {
                int n = in.read(data, length, data.length - length);
                if (n == -1) break;
                length += n;
            }
            if (length == data.length) throw new IOException();
            String raw = new String(data, 0, length, StandardCharsets.UTF_8);
            Endpoint endpoint = new Endpoint(raw);
            runOnUiThread(() -> {
                if (!isFinishing() && !isDestroyed()) confirm(endpoint, raw);
            });
        } catch (Exception invalid) {
            runOnUiThread(() -> message.setText("Couldn’t read that file. Choose starlens-phone.json from Downloads."));
        }
    }

    private boolean allowed() {
        return checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED;
    }

    private void denied() {
        message.setText("Allow camera access to scan. You can also go back to Settings to pair without scanning.");
        retry.setText(shouldShowRequestPermissionRationale(Manifest.permission.CAMERA)
                ? "Allow camera" : "Open app permissions");
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (pairingFile != null) return;
        if (!allowed()) denied();
        else if (scanning) start();
    }

    @Override protected void onPause() {
        resumed = false;
        stopCamera();
        super.onPause();
    }

    private void start() {
        if (!resumed || !scanning) return;
        stopCamera();
        int current = session;
        retry.setText("Restart camera");
        message.setText("Opening camera…");
        lastFrame = SystemClock.elapsedRealtime();
        firstFrame = 0;
        view.postDelayed(checkFrames, 5000);
        ListenableFuture<ProcessCameraProvider> future = ProcessCameraProvider.getInstance(this);
        future.addListener(() -> {
            if (session != current || isFinishing()) return;
            try {
                provider = future.get();
                // The main camera can still own its bindings while stopped. It rebinds on return.
                provider.unbindAll();
                preview = new Preview.Builder().build();
                preview.setSurfaceProvider(view.getSurfaceProvider());
                ResolutionSelector resolution = new ResolutionSelector.Builder()
                        .setResolutionStrategy(new ResolutionStrategy(new Size(1920, 1440),
                                ResolutionStrategy.FALLBACK_RULE_CLOSEST_LOWER_THEN_HIGHER))
                        .build();
                analysis = new ImageAnalysis.Builder()
                        .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                        .setResolutionSelector(resolution).build();
                worker = Executors.newSingleThreadExecutor();
                PairCodeReader detector = reader = new PairCodeReader();
                analysis.setAnalyzer(worker, frame -> analyze(frame, current, detector));
                camera = provider.bindToLifecycle(this, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis);
            } catch (Exception unavailable) {
                stopCamera();
                message.setText("Camera unavailable. Close other camera apps, then retry.");
            }
        }, ContextCompat.getMainExecutor(this));
    }

    private void stopCamera() {
        session++;  // Ignore stale callbacks from an earlier camera or activity.
        if (view != null) view.removeCallbacks(checkFrames);
        if (analysis != null) analysis.clearAnalyzer();
        if (provider != null && preview != null) provider.unbind(preview, analysis);
        if (worker != null) {
            worker.execute(reader::close);
            worker.shutdown();
        }
        analysis = null;
        preview = null;
        worker = null;
        reader = null;
        camera = null;
    }

    private void analyze(ImageProxy frame, int current, PairCodeReader detector) {
        String raw;
        try {
            raw = detector.read(frame);
        } catch (RuntimeException unavailable) {
            // A camera shutting down may invalidate a frame before delivery.
            return;
        } finally {
            frame.close();
        }
        runOnUiThread(() -> {
            if (current != session || isFinishing()) return;
            long now = SystemClock.elapsedRealtime();
            if (firstFrame == 0 || now - lastFrame >= 5000) {
                firstFrame = now;
                message.setText("Scanning… Tap the code to focus.");
            }
            lastFrame = now;
            if (raw == null) return;
            Endpoint endpoint;
            try {
                endpoint = new Endpoint(raw);
            } catch (Exception invalid) {
                message.setText("Use the private Android pairing code, not the download link.");
                firstFrame = now;
                return;
            }
            scanning = false;
            stopCamera();
            confirm(endpoint, raw);
        });
    }

    private void confirm(Endpoint endpoint, String raw) {
        retry.setVisibility(View.GONE);
        message.setText(pairingFile == null ? "Pairing code found" : "Pairing file ready");
        int count = Inbox.ids(this).size();
        String queued = count == 0 ? "" : "\n\nThis includes " + count + " queued now.";
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("Connect this inbox?")
                .setMessage(endpoint.origin + "\n\nYour captures and library selections will be shared with agents connected to this inbox." + queued)
                .setNegativeButton("Cancel", (d, w) -> finish()).setOnCancelListener(d -> finish())
                .setPositiveButton("Connect", (d, w) -> {
                    message.setText("Checking access…");
                    verifier.execute(() -> verify(endpoint, raw));
                }).create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
    }

    private void verify(Endpoint endpoint, String raw) {
        try {
            if (endpoint.verify()) {
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    Inbox.prefs(this).edit().putString("endpoint", raw).remove("sent").apply();
                    Inbox.resume(this, true);
                    Toast.makeText(this, pairingFile == null ? "Inbox connected"
                            : "Inbox connected. Delete starlens-phone.json from Downloads.", Toast.LENGTH_LONG).show();
                    finish();
                });
                return;
            }
        } catch (Exception ignored) {
            // Do not expose network details or credentials.
        }
        runOnUiThread(() -> {
            if (isFinishing() || isDestroyed()) return;
            message.setText("Couldn’t connect. Check your internet and try again with the latest pairing details.");
            if (pairingFile == null) retry.setText("Scan again");
            retry.setVisibility(View.VISIBLE);
        });
    }

    @Override protected void onDestroy() {
        verifier.shutdown();
        super.onDestroy();
    }
}
