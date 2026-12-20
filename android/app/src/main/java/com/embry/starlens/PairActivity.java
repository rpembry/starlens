package com.embry.starlens;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.view.WindowManager;
import android.widget.TextView;
import android.util.Size;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.camera.core.CameraSelector;
import androidx.camera.core.ImageAnalysis;
import androidx.camera.core.ImageProxy;
import androidx.camera.core.Preview;
import androidx.camera.lifecycle.ProcessCameraProvider;
import androidx.camera.view.PreviewView;
import androidx.core.content.ContextCompat;

import com.google.common.util.concurrent.ListenableFuture;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.nio.ByteBuffer;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

@SuppressLint("SetTextI18n")
public final class PairActivity extends Screen {
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private final AtomicBoolean scanning=new AtomicBoolean(true);
    private TextView message;
    private PreviewView view;
    private final ActivityResultLauncher<String> permission=registerForActivityResult(
            new ActivityResultContracts.RequestPermission(), ok -> {
                if(ok) start();
                else message.setText("Allow camera access in Android Settings to scan.");
            });

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        heading("Scan pairing code","Settings");
        note("Open Set up on your Starlens site on another screen. Point this camera at the private Android code.");
        view=new PreviewView(this);
        view.setImplementationMode(PreviewView.ImplementationMode.COMPATIBLE);
        view.setScaleType(PreviewView.ScaleType.FIT_CENTER);
        add(view,22);
        view.getLayoutParams().height=dp(340);
        message=label("Looking for a Starlens code…",16,SKY,true);
        add(message,16);
        note("The code contains your upload credentials. Keep it private.");
        if(ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA)==PackageManager.PERMISSION_GRANTED)
            start();
        else permission.launch(Manifest.permission.CAMERA);
    }

    @SuppressWarnings("deprecation")
    private void start() {
        ListenableFuture<ProcessCameraProvider> future=ProcessCameraProvider.getInstance(this);
        future.addListener(() -> {
            if(isDestroyed() || isFinishing()) return;
            try {
                ProcessCameraProvider provider=future.get();
                Preview preview=new Preview.Builder().build();
                preview.setSurfaceProvider(view.getSurfaceProvider());
                ImageAnalysis analyzer=new ImageAnalysis.Builder()
                        .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                        .setTargetResolution(new Size(1280,960)).build();
                analyzer.setAnalyzer(worker,this::decode);
                provider.bindToLifecycle(this,CameraSelector.DEFAULT_BACK_CAMERA,preview,analyzer);
            } catch(Exception e) { message.setText("Camera unavailable. Close other camera apps and try again."); }
        },ContextCompat.getMainExecutor(this));
    }

    private void decode(ImageProxy frame) {
        try {
            if(!scanning.get()) return;
            ImageProxy.PlaneProxy plane=frame.getPlanes()[0];
            ByteBuffer y=plane.getBuffer();
            int stride=plane.getRowStride(), w=frame.getWidth(), h=frame.getHeight();
            byte[] data=new byte[stride*h];
            y.get(data,0,Math.min(data.length,y.remaining()));
            PlanarYUVLuminanceSource luminance=new PlanarYUVLuminanceSource(data,stride,h,0,0,w,h,false);
            String raw=new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(luminance))).getText();
            try {
                Endpoint endpoint=new Endpoint(raw);
                if(scanning.compareAndSet(true,false)) runOnUiThread(() -> confirm(endpoint,raw));
            } catch(Exception invalid) {
                runOnUiThread(() -> message.setText("Use the private pairing code, not the download code."));
            }
        } catch(ReaderException ignored) { /* Wait for the next frame. */ }
        finally { frame.close(); }
    }

    private void confirm(Endpoint endpoint,String raw) {
        if(isFinishing() || isDestroyed()) return;
        int count=Inbox.ids(this).size();
        String queued=count==0 ? "" : "\n\nThis includes " + count + " queued now.";
        new AlertDialog.Builder(this).setTitle("Connect this inbox?")
                .setMessage(endpoint.origin+"\n\nYour captures and library selections will be shared with agents connected to this inbox."+queued)
                .setNegativeButton("Cancel",(d,w) -> finish()).setOnCancelListener(d -> finish())
                .setPositiveButton("Connect",(d,w) -> {
                    message.setText("Checking access…");
                    worker.execute(() -> {
                        boolean ok;
                        try { ok=endpoint.verify(); } catch(Exception e) { ok=false; }
                        if(ok) runOnUiThread(() -> {
                            if(isFinishing() || isDestroyed()) return;
                            Inbox.prefs(this).edit().putString("endpoint",raw).remove("sent").apply();
                            Inbox.resume(this,true);
                            finish();
                        });
                        else runOnUiThread(() -> {
                            message.setText("Couldn't connect. Check your internet and scan the current code again.");
                            view.postDelayed(() -> scanning.set(true),3000);
                        });
                    });
                }).show();
    }

    @Override protected void onDestroy() { worker.shutdown(); super.onDestroy(); }
}
