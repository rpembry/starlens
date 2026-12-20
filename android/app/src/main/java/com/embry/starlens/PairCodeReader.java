package com.embry.starlens;

import android.media.Image;

import androidx.annotation.OptIn;
import androidx.camera.core.ExperimentalGetImage;
import androidx.camera.core.ImageProxy;

import com.google.android.gms.tasks.Tasks;
import com.google.mlkit.vision.barcode.BarcodeScanner;
import com.google.mlkit.vision.barcode.BarcodeScannerOptions;
import com.google.mlkit.vision.barcode.BarcodeScanning;
import com.google.mlkit.vision.barcode.common.Barcode;
import com.google.mlkit.vision.common.InputImage;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.nio.ByteBuffer;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutionException;

/** Runs on one analysis thread. No frame or QR payload is written to storage. */
final class PairCodeReader implements AutoCloseable {
    private BarcodeScanner scanner;
    private boolean initialized;
    private int misses;

    @OptIn(markerClass = ExperimentalGetImage.class)
    String read(ImageProxy frame) {
        String otherCode = null;
        try {
            if (!initialized) {
                initialized = true;
                BarcodeScannerOptions options = new BarcodeScannerOptions.Builder()
                        .setBarcodeFormats(Barcode.FORMAT_QR_CODE).build();
                scanner = BarcodeScanning.getClient(options);
            }
            Image image = frame.getImage();
            if (image != null && scanner != null) {
                InputImage input = InputImage.fromMediaImage(image,
                        frame.getImageInfo().getRotationDegrees());
                // Keep the proxy alive until the bundled detector releases the image.
                List<Barcode> results = Tasks.await(scanner.process(input));
                for (Barcode code : results) {
                    String raw = code.getRawValue();
                    if (raw == null) continue;
                    // Both a download QR and a pairing QR may be in the same frame.
                    if (raw.trim().startsWith("{")) {
                        try {
                            new Endpoint(raw);
                            return raw;
                        } catch (Exception ignored) {
                            // Keep looking for a valid pairing code in this frame.
                        }
                    }
                    otherCode = raw;
                }
                // A second decoder helps with screen patterns. Avoid running both on every frame.
                if (++misses % 4 != 0) return otherCode;
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return null;
        } catch (ExecutionException | RuntimeException | LinkageError ignored) {
            // A device without a working ML Kit runtime can still use the CPU decoder.
        }
        ImageProxy.PlaneProxy y = frame.getPlanes()[0];
        String result = readLuma(y.getBuffer(), y.getRowStride(), y.getPixelStride(),
                frame.getWidth(), frame.getHeight());
        return result != null ? result : otherCode;
    }

    static String readLuma(ByteBuffer input, int rowStride, int pixelStride, int width, int height) {
        ByteBuffer plane = input.duplicate();
        plane.rewind();
        byte[] pixels = new byte[width * height];
        for (int row = 0; row < height; row++) {
            int offset = row * rowStride;
            if (pixelStride == 1) {
                plane.position(offset);
                plane.get(pixels, row * width, width);
            } else {
                for (int x = 0; x < width; x++) {
                    pixels[row * width + x] = plane.get(offset + x * pixelStride);
                }
            }
        }
        PlanarYUVLuminanceSource luminance = new PlanarYUVLuminanceSource(
                pixels, width, height, 0, 0, width, height, false);
        try {
            return new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(luminance)),
                    Collections.singletonMap(DecodeHintType.TRY_HARDER, Boolean.TRUE)).getText();
        } catch (ReaderException notDecoded) {
            return null;
        }
    }

    @Override public void close() {
        if (scanner != null) scanner.close();
    }
}
