package com.embry.starlens;

import android.Manifest;
import android.annotation.SuppressLint;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.hardware.camera2.CameraCharacteristics;
import android.net.Uri;
import android.os.Bundle;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.OrientationEventListener;
import android.view.ScaleGestureDetector;
import android.widget.Toast;

import androidx.activity.ComponentActivity;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.PickVisualMediaRequest;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.camera.core.Camera;
import androidx.camera.core.CameraSelector;
import androidx.camera.core.CameraState;
import androidx.camera.core.FocusMeteringAction;
import androidx.camera.core.FocusMeteringResult;
import androidx.camera.camera2.interop.Camera2CameraInfo;
import androidx.camera.camera2.interop.ExperimentalCamera2Interop;
import androidx.annotation.OptIn;
import androidx.camera.core.ImageCapture;
import androidx.camera.core.ImageCaptureException;
import androidx.camera.core.MeteringPoint;
import androidx.camera.core.Preview;
import androidx.camera.core.UseCase;
import androidx.camera.core.ZoomState;
import androidx.camera.core.resolutionselector.AspectRatioStrategy;
import androidx.camera.core.resolutionselector.ResolutionSelector;
import androidx.camera.lifecycle.ProcessCameraProvider;
import androidx.camera.video.FileOutputOptions;
import androidx.camera.video.PendingRecording;
import androidx.camera.video.Recorder;
import androidx.camera.video.Recording;
import androidx.camera.video.VideoCapture;
import androidx.camera.video.VideoRecordEvent;
import androidx.core.content.ContextCompat;
import androidx.core.view.WindowCompat;

import com.google.common.util.concurrent.ListenableFuture;

import java.io.File;
import java.io.IOException;
import java.util.Locale;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;

public final class MainActivity extends ComponentActivity {
    private CameraPanel ui;
    private Executor main;
    private OrientationEventListener orientation;
    private int rotation;
    private ProcessCameraProvider provider;
    private Camera camera;
    private Preview preview;
    private ImageCapture still;
    private VideoCapture<Recorder> movie;
    private Recording recording;
    private boolean resumed, starting, ready, video, sound, saving, returning;
    private String light = "torch", defaultLight;
    private ListenableFuture<Void> torchChange;
    private ListenableFuture<FocusMeteringResult> focusRequest;
    private boolean delay, counting;
    private long manualFocusUntil;
    private ReplyPanel replies;

    private final Runnable delayedPhoto = () -> {
        if (!counting) return;
        counting = false;
        render();
        if (resumed && ready && !video && !saving && still != null) capture();
    };

    private final ActivityResultLauncher<String> cameraPermission =
            registerForActivityResult(new ActivityResultContracts.RequestPermission(), granted -> {
                if (granted) openCamera();
                else showPermission();
            });
    private final ActivityResultLauncher<String> micPermission =
            registerForActivityResult(new ActivityResultContracts.RequestPermission(), granted -> {
                sound = granted;
                if (!granted) toast("Microphone off. Videos will be silent.");
                render();
            });
    private final ActivityResultLauncher<PickVisualMediaRequest> picker =
            registerForActivityResult(new ActivityResultContracts.PickMultipleVisualMedia(), uris -> {
                if (!uris.isEmpty()) {
                    Inbox.importMedia(getApplicationContext(), uris);
                    ui.showHint("Adding " + uris.size() + " from Library");
                }
            });

    private final Runnable pollQueue = new Runnable() {
        @Override public void run() {
            replies.refresh();
            ui.postDelayed(this, 1000);
        }
    };

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        main = ContextCompat.getMainExecutor(this);
        ui = new CameraPanel(this);
        setContentView(ui);
        delay = Inbox.prefs(this).getBoolean("delay", false);
        replies = new ReplyPanel(this, ui);
        ui.status.setOnClickListener(v -> {
            if (Inbox.paired(this)) replies.open();
            else openSettings();
        });
        ui.replies.setOnClickListener(v -> replies.open());
        ui.settings.setOnClickListener(v -> openSettings());
        ui.delay.setOnClickListener(v -> {
            delay = !delay;
            Inbox.prefs(this).edit().putBoolean("delay", delay).apply();
            render();
            ui.showHint(delay ? "One-second timer on" : "Timer off");
        });
        ui.library.setOnClickListener(v -> chooseMedia());
        ui.photo.setOnClickListener(v -> switchMode(false));
        ui.video.setOnClickListener(v -> switchMode(true));
        ui.torch.setOnClickListener(v -> selectLight("torch"));
        ui.off.setOnClickListener(v -> selectLight("off"));
        ui.flash.setOnClickListener(v -> selectLight("flash"));
        ui.mic.setOnClickListener(v -> {
            if (sound || granted(Manifest.permission.RECORD_AUDIO)) {
                sound = !sound;
                render();
            } else {
                micPermission.launch(Manifest.permission.RECORD_AUDIO);
            }
        });
        ui.retry.setOnClickListener(v -> retry());
        ui.shutter.setOnClickListener(v -> shutter());
        gestures();
        orientation = new OrientationEventListener(this) {
            @Override public void onOrientationChanged(int degrees) {
                if (degrees != ORIENTATION_UNKNOWN) rotation = UseCase.snapToSurfaceRotation(degrees);
            }
        };
        render();
        if (!granted(Manifest.permission.CAMERA)) {
            showPermission();
            if (state == null && !getPreferences(MODE_PRIVATE).getBoolean("asked", false)) {
                getPreferences(MODE_PRIVATE).edit().putBoolean("asked", true).apply();
                cameraPermission.launch(Manifest.permission.CAMERA);
            }
        }
    }

    @Override protected void onStart() {
        super.onStart();
        String preference = Inbox.defaultLight(this);
        if (!returning || !preference.equals(defaultLight)) light = preference;
        defaultLight = preference;
        returning = false;
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        rotation = getWindowManager().getDefaultDisplay().getRotation();
        if (orientation.canDetectOrientation()) orientation.enable();
        sound &= granted(Manifest.permission.RECORD_AUDIO);
        pollQueue.run();
        if (!granted(Manifest.permission.CAMERA)) showPermission();
        else if (camera == null || !provider.isBound(preview)) openCamera();
        else applyLight();
    }

    @Override protected void onPause() {
        resumed = false;
        cancelDelay();
        focusRequest = null;
        ui.clearFocusIndicator();
        manualFocusUntil = 0;
        replies.pause();
        orientation.disable();
        ui.removeCallbacks(pollQueue);
        if (recording != null) stopVideo();
        torchChange = null;
        if (hasLight() && ready) camera.getCameraControl().enableTorch(false);
        super.onPause();
    }

    @Override protected void onDestroy() {
        replies.close();
        super.onDestroy();
    }

    private void openSettings() {
        returning = true;
        Inbox.openSettings(this);
    }

    private void chooseMedia() {
        returning = true;
        try {
            picker.launch(new PickVisualMediaRequest.Builder()
                    .setMediaType(ActivityResultContracts.PickVisualMedia.ImageAndVideo.INSTANCE)
                    .setOrderedSelection(true).build());
        } catch (ActivityNotFoundException e) {
            toast("No photo picker installed");
        }
    }

    private boolean granted(String permission) {
        return checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED;
    }

    private void showPermission() {
        ready = false;
        ui.cameraState("Camera access is off. Library still works.",
                shouldShowRequestPermissionRationale(Manifest.permission.CAMERA)
                        ? "Allow camera" : "App permissions");
        render();
    }

    private void retry() {
        if (granted(Manifest.permission.CAMERA)) openCamera();
        else if (shouldShowRequestPermissionRationale(Manifest.permission.CAMERA)) {
            cameraPermission.launch(Manifest.permission.CAMERA);
        } else {
            startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName())));
        }
    }

    private void switchMode(boolean toVideo) {
        if (video == toVideo) return;
        video = toVideo;
        if (granted(Manifest.permission.CAMERA)) openCamera();
        else render();
    }

    private void openCamera() {
        if (!resumed || starting) return;
        ready = false;
        starting = true;
        ui.cameraState("Opening camera…", null);
        render();
        ListenableFuture<ProcessCameraProvider> result = ProcessCameraProvider.getInstance(this);
        result.addListener(() -> {
            starting = false;
            if (!resumed) return;
            try {
                provider = result.get();
                bind();
            } catch (Exception failure) {
                ready = false;
                ui.cameraState("Camera unavailable. You can still use Library.", "Retry");
                render();
            }
        }, main);
    }

    private void bind() throws Exception {
        focusRequest = null;
        ui.clearFocusIndicator();
        manualFocusUntil = 0;
        if (camera != null) camera.getCameraInfo().getCameraState().removeObservers(this);
        camera = null;
        torchChange = null;
        if (preview != null) provider.unbind(preview, still, movie);
        CameraSelector lens = provider.hasCamera(CameraSelector.DEFAULT_BACK_CAMERA)
                ? CameraSelector.DEFAULT_BACK_CAMERA : CameraSelector.DEFAULT_FRONT_CAMERA;
        AspectRatioStrategy ratio = video ? AspectRatioStrategy.RATIO_16_9_FALLBACK_AUTO_STRATEGY
                : AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY;
        preview = new Preview.Builder().setResolutionSelector(new ResolutionSelector.Builder()
                .setAspectRatioStrategy(ratio).build()).build();
        preview.setSurfaceProvider(ui.preview.getSurfaceProvider());

        // Two simultaneous use cases keep full-resolution stills available on older phones.
        still = null;
        movie = null;
        if (video) {
            movie = VideoCapture.withOutput(new Recorder.Builder().build());
            camera = provider.bindToLifecycle(this, lens, preview, movie);
        } else {
            still = new ImageCapture.Builder()
                    .setCaptureMode(ImageCapture.CAPTURE_MODE_MAXIMIZE_QUALITY).build();
            camera = provider.bindToLifecycle(this, lens, preview, still);
        }
        camera.getCameraInfo().getCameraState().observe(this, state -> {
            ready = state.getType() == CameraState.Type.OPEN;
            if (ready) {
                ui.cameraState(null, null);
                applyLight();
            } else {
                cancelDelay();
                if (state.getError() != null || state.getType() == CameraState.Type.PENDING_OPEN) {
                    ui.cameraState("Camera unavailable. Check other apps and camera access.", "Retry");
                }
                render();
            }
        });
    }

    private boolean hasLight() {
        return camera != null && camera.getCameraInfo().hasFlashUnit();
    }

    private String activeLight() {
        return !hasLight() || (video && light.equals("flash")) ? "off" : light;
    }

    private void selectLight(String mode) {
        light = mode;
        applyLight();
    }

    private void applyLight() {
        render();
        if (!resumed || !ready || !hasLight()) return;
        String mode = activeLight();
        if (still != null) {
            still.setFlashMode(mode.equals("flash")
                    ? ImageCapture.FLASH_MODE_ON : ImageCapture.FLASH_MODE_OFF);
        }
        ListenableFuture<Void> change = camera.getCameraControl().enableTorch(mode.equals("torch"));
        torchChange = change;
        change.addListener(() -> {
            if (torchChange != change || !resumed || !ready) return;
            try {
                change.get();
            } catch (Exception failure) {
                light = "off";
                if (still != null) still.setFlashMode(ImageCapture.FLASH_MODE_OFF);
                render();
                toast("Light unavailable. Check the phone’s flashlight.");
            }
        }, main);
    }

    private void render() {
        ui.update(video, sound, activeLight(), ready && hasLight(), ready,
                saving || counting, recording != null);
        ui.delayState(delay, counting);
    }

    @OptIn(markerClass = ExperimentalCamera2Interop.class)
    private boolean supportsFocus(MeteringPoint point) {
        FocusMeteringAction af = new FocusMeteringAction.Builder(point, FocusMeteringAction.FLAG_AF).build();
        if (!camera.getCameraInfo().isFocusMeteringSupported(af)) return false;
        // Fixed-focus lenses may accept metering points without running an AF scan.
        int[] modes = Camera2CameraInfo.from(camera.getCameraInfo())
                .getCameraCharacteristic(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES);
        if (modes != null) for (int mode : modes) {
            if (mode == CameraCharacteristics.CONTROL_AF_MODE_AUTO
                    || mode == CameraCharacteristics.CONTROL_AF_MODE_MACRO) return true;
        }
        return false;
    }

    private void focusAt(float x, float y, boolean manual) {
        if (!ready || camera == null) return;
        MeteringPoint point = ui.preview.getMeteringPointFactory().createPoint(x, y);
        try {
            if (!supportsFocus(point)) {
                if (manual) ui.showHint("Tap focus unavailable on this lens");
                return;
            }
            if (manual) manualFocusUntil = SystemClock.elapsedRealtime() + 4000;
            FocusMeteringAction action = new FocusMeteringAction.Builder(point)
                    .setAutoCancelDuration(4, TimeUnit.SECONDS).build();
            ui.focus(x, y, 0xFFA7DCFF, 4000);
            if (manual) ui.showHint("Focusing…");
            ListenableFuture<FocusMeteringResult> task = camera.getCameraControl().startFocusAndMetering(action);
            focusRequest = task;
            task.addListener(() -> {
                if (!resumed || !ready || focusRequest != task) return;
                boolean focused;
                try {
                    focused = task.get().isFocusSuccessful();
                } catch (Exception unavailable) {
                    focused = false;
                }
                ui.focus(x, y, focused ? 0xFF86E7B9 : 0xFFFFD497, 1500);
                if (!focused) manualFocusUntil = 0;
                if (!saving && !counting) ui.showHint(focused ? "Focused" : "Focus not confirmed · tap to retry");
            }, main);
        } catch (RuntimeException unavailable) {
            manualFocusUntil = 0;
            ui.clearFocusIndicator();
            if (manual) ui.showHint("Tap focus unavailable");
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private void gestures() {
        GestureDetector tap = new GestureDetector(this, new GestureDetector.SimpleOnGestureListener() {
            @Override public boolean onDown(MotionEvent e) { return true; }
            @Override public boolean onSingleTapUp(MotionEvent e) {
                if (!ready || saving || counting) return false;
                focusAt(e.getX(), e.getY(), true);
                return true;
            }
        });
        ScaleGestureDetector pinch = new ScaleGestureDetector(this,
                new ScaleGestureDetector.SimpleOnScaleGestureListener() {
                    @Override public boolean onScale(ScaleGestureDetector detector) {
                        if (!ready || saving || counting) return false;
                        ZoomState zoom = camera.getCameraInfo().getZoomState().getValue();
                        if (zoom == null) return false;
                        float ratio = zoom.getZoomRatio() * detector.getScaleFactor();
                        ratio = Math.max(zoom.getMinZoomRatio(), Math.min(zoom.getMaxZoomRatio(), ratio));
                        camera.getCameraControl().setZoomRatio(ratio);
                        ui.showHint(String.format(Locale.getDefault(), "%.1f×", ratio));
                        return true;
                    }
                });
        ui.preview.setOnTouchListener((view, event) -> {
            pinch.onTouchEvent(event);
            tap.onTouchEvent(event);
            return true;
        });
    }

    private void shutter() {
        if (counting) {
            cancelDelay();
            ui.showHint("Timer cancelled");
            return;
        }
        if (saving) return;
        if (recording != null) {
            stopVideo();
            return;
        }
        if (!ready || !resumed) return;
        if (delay && !video) {
            counting = true;
            render();
            if (SystemClock.elapsedRealtime() >= manualFocusUntil)
                focusAt(ui.preview.getWidth() / 2f, ui.preview.getHeight() / 2f, false);
            ui.showHint("Hold steady · tap shutter to cancel");
            ui.postDelayed(delayedPhoto, 1000);
        } else capture();
    }

    private void cancelDelay() {
        if (!counting) return;
        ui.removeCallbacks(delayedPhoto);
        if (manualFocusUntil == 0 && focusRequest != null && camera != null) {
            focusRequest = null;
            camera.getCameraControl().cancelFocusAndMetering();
            ui.clearFocusIndicator();
        }
        counting = false;
        render();
    }

    private void capture() {
        File file;
        try {
            file = Inbox.newCapture(this, video);
        } catch (IOException error) {
            toast("Cannot save capture. Check free space.");
            return;
        }
        try {
            if (video) startVideo(file);
            else takePhoto(file);
        } catch (RuntimeException error) {
            finish(file, false);
        }
    }

    private void takePhoto(File file) {
        saving = true;
        render();
        still.setTargetRotation(rotation);
        still.takePicture(new ImageCapture.OutputFileOptions.Builder(file).build(), main,
                new ImageCapture.OnImageSavedCallback() {
                    @Override public void onImageSaved(ImageCapture.OutputFileResults result) {
                        ui.snap();
                        finish(file, true);
                    }

                    @Override public void onError(ImageCaptureException error) {
                        finish(file, false);
                    }
                });
    }

    private void startVideo(File file) {
        movie.setTargetRotation(rotation);
        PendingRecording next = movie.getOutput().prepareRecording(this,
                new FileOutputOptions.Builder(file).build());
        if (sound && checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED) next = next.withAudioEnabled();
        ui.time("●  00:00");
        recording = next.start(main, event -> {
            if (event instanceof VideoRecordEvent.Finalize end) {
                int error = end.getError();
                boolean partial = error == VideoRecordEvent.Finalize.ERROR_SOURCE_INACTIVE
                        || error == VideoRecordEvent.Finalize.ERROR_INSUFFICIENT_STORAGE
                        || error == VideoRecordEvent.Finalize.ERROR_FILE_SIZE_LIMIT_REACHED;
                finish(file, !end.hasError() || (partial && file.length() > 0));
            } else {
                long seconds = TimeUnit.NANOSECONDS.toSeconds(event.getRecordingStats()
                        .getRecordedDurationNanos());
                ui.time(String.format(Locale.ROOT, "●  %02d:%02d", seconds / 60, seconds % 60));
            }
        });
        render();
    }

    private void stopVideo() {
        if (saving) return;
        saving = true;
        render();
        recording.stop();
    }

    private void finish(File file, boolean success) {
        recording = null;
        saving = false;
        render();
        if (success) {
            Inbox.submit(getApplicationContext(), file);
            ui.showHint(video ? "Video queued" : "Photo queued");
        } else {
            file.delete();  // Discard only our failed, incomplete CameraX output.
            toast("Capture failed. Please try again.");
        }
    }

    private void toast(String message) {
        Toast.makeText(getApplicationContext(), message, Toast.LENGTH_LONG).show();
    }
}
