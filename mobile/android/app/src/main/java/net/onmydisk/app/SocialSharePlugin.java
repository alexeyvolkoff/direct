package net.onmydisk.app;

import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.media.MediaScannerConnection;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import android.util.Log;

import androidx.core.content.FileProvider;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.util.List;
import java.util.Locale;

@CapacitorPlugin(name = "SocialShare")
public class SocialSharePlugin extends Plugin {
    private static final String TAG = "SocialSharePlugin";
    private static final String CACHE_SUBDIR = "social_share";
    private static final String GALLERY_ALBUM = "DirectPhotobooth";

    private static final class DecodedImage {
        final byte[] bytes;
        final String mimeType;
        final String extension;

        DecodedImage(byte[] bytes, String mimeType, String extension) {
            this.bytes = bytes;
            this.mimeType = mimeType;
            this.extension = extension;
        }
    }

    private DecodedImage decodeDataUrl(String dataUrl) {
        if (dataUrl == null || dataUrl.isEmpty()) {
            throw new IllegalArgumentException("Missing dataUrl");
        }
        String mimeType = "image/png";
        String base64Payload = dataUrl.trim();
        if (base64Payload.startsWith("data:")) {
            int commaIdx = base64Payload.indexOf(',');
            if (commaIdx <= 0) {
                throw new IllegalArgumentException("Malformed data URL");
            }
            String header = base64Payload.substring(5, commaIdx);
            int semiIdx = header.indexOf(';');
            if (semiIdx > 0) {
                mimeType = header.substring(0, semiIdx).trim().toLowerCase(Locale.US);
            } else if (!header.isEmpty()) {
                mimeType = header.trim().toLowerCase(Locale.US);
            }
            base64Payload = base64Payload.substring(commaIdx + 1);
        }
        String ext = "png";
        if (mimeType.contains("jpeg") || mimeType.contains("jpg")) {
            mimeType = "image/jpeg";
            ext = "jpg";
        } else if (mimeType.contains("webp")) {
            mimeType = "image/webp";
            ext = "webp";
        } else {
            mimeType = "image/png";
            ext = "png";
        }
        byte[] bytes = Base64.decode(base64Payload, Base64.DEFAULT);
        if (bytes == null || bytes.length == 0) {
            throw new IllegalArgumentException("Empty decoded image");
        }
        return new DecodedImage(bytes, mimeType, ext);
    }

    private String sanitizeFilename(String rawName, String defaultExt) {
        String base = (rawName == null || rawName.trim().isEmpty())
                ? ("direct-booth-" + System.currentTimeMillis() + "." + defaultExt)
                : rawName.trim();
        base = base.replaceAll("[^a-zA-Z0-9._-]", "_");
        if (!base.contains(".")) {
            base = base + "." + defaultExt;
        }
        return base;
    }

    private void pruneOldCacheFiles(File dir) {
        try {
            File[] files = dir.listFiles();
            if (files == null) return;
            long cutoff = System.currentTimeMillis() - (60L * 60L * 1000L);
            for (File f : files) {
                if (f.isFile() && f.lastModified() < cutoff) {
                    //noinspection ResultOfMethodCallIgnored
                    f.delete();
                }
            }
        } catch (Exception ignored) {}
    }

    private String[] candidatePackagesForPlatform(String platform) {
        if (platform == null) return new String[0];
        switch (platform.trim().toLowerCase(Locale.US)) {
            case "instagram":
                return new String[]{"com.instagram.android"};
            case "facebook":
                return new String[]{"com.facebook.katana", "com.facebook.lite"};
            case "x":
            case "twitter":
                return new String[]{"com.twitter.android"};
            default:
                return new String[0];
        }
    }

    private void copyToClipboard(Context ctx, String text) {
        if (text == null || text.isEmpty()) return;
        try {
            ClipboardManager cb = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
            if (cb != null) {
                cb.setPrimaryClip(ClipData.newPlainText("Direct Photobooth", text));
            }
        } catch (Exception e) {
            Log.w(TAG, "Clipboard copy failed", e);
        }
    }

    @PluginMethod
    public void shareImage(PluginCall call) {
        String dataUrl = call.getString("dataUrl", "");
        String rawFilename = call.getString("filename", "direct-booth.png");
        String title = call.getString("title", "Direct Photobooth");
        String text = call.getString("text", "");
        String platform = call.getString("platform", "");

        if (dataUrl == null || dataUrl.isEmpty()) {
            call.reject("dataUrl is required");
            return;
        }

        final android.app.Activity activity = getActivity();
        if (activity == null) {
            call.reject("Activity unavailable");
            return;
        }

        new Thread(() -> {
            try {
                Context ctx = getContext();
                DecodedImage img = decodeDataUrl(dataUrl);
                String safeName = sanitizeFilename(rawFilename, img.extension);

                File shareDir = new File(ctx.getCacheDir(), CACHE_SUBDIR);
                if (!shareDir.exists()) {
                    //noinspection ResultOfMethodCallIgnored
                    shareDir.mkdirs();
                }
                pruneOldCacheFiles(shareDir);

                File outFile = new File(shareDir, safeName);
                try (FileOutputStream fos = new FileOutputStream(outFile)) {
                    fos.write(img.bytes);
                    fos.flush();
                }

                Uri contentUri = FileProvider.getUriForFile(
                        ctx,
                        ctx.getPackageName() + ".fileprovider",
                        outFile
                );

                String captionCopiedPlatform = platform != null ? platform.trim().toLowerCase(Locale.US) : "";
                boolean copiedCaption = false;
                if (!text.isEmpty() && ("instagram".equals(captionCopiedPlatform) || "facebook".equals(captionCopiedPlatform))) {
                    activity.runOnUiThread(() -> copyToClipboard(ctx, text));
                    copiedCaption = true;
                }

                Intent baseIntent = new Intent(Intent.ACTION_SEND);
                baseIntent.setType(img.mimeType);
                baseIntent.putExtra(Intent.EXTRA_STREAM, contentUri);
                if (!title.isEmpty()) {
                    baseIntent.putExtra(Intent.EXTRA_SUBJECT, title);
                }
                if (!text.isEmpty()) {
                    baseIntent.putExtra(Intent.EXTRA_TEXT, text);
                }
                baseIntent.setClipData(ClipData.newRawUri(title, contentUri));
                baseIntent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);

                PackageManager pm = ctx.getPackageManager();
                String matchedPackage = null;
                for (String pkg : candidatePackagesForPlatform(platform)) {
                    Intent probe = new Intent(baseIntent);
                    probe.setPackage(pkg);
                    List<ResolveInfo> handlers = pm.queryIntentActivities(probe, PackageManager.MATCH_DEFAULT_ONLY);
                    if (handlers != null && !handlers.isEmpty()) {
                        matchedPackage = pkg;
                        break;
                    }
                }

                final String targetPkg = matchedPackage;
                final boolean didCopyCaption = copiedCaption;
                activity.runOnUiThread(() -> {
                    try {
                        if (targetPkg != null) {
                            Intent directIntent = new Intent(baseIntent);
                            directIntent.setPackage(targetPkg);
                            ctx.grantUriPermission(targetPkg, contentUri, Intent.FLAG_GRANT_READ_URI_PERMISSION);
                            try {
                                activity.startActivity(directIntent);
                                JSObject res = new JSObject();
                                res.put("shared", true);
                                res.put("target", targetPkg);
                                res.put("captionCopied", didCopyCaption);
                                call.resolve(res);
                                return;
                            } catch (ActivityNotFoundException ignored) {
                                // Fall through to system share sheet
                            }
                        }

                        Intent chooser = Intent.createChooser(baseIntent, title);
                        chooser.setClipData(ClipData.newRawUri(title, contentUri));
                        chooser.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                        activity.startActivity(chooser);

                        JSObject res = new JSObject();
                        res.put("shared", true);
                        res.put("target", "chooser");
                        res.put("captionCopied", didCopyCaption);
                        call.resolve(res);
                    } catch (Exception e) {
                        Log.e(TAG, "Failed to launch share intent", e);
                        call.reject("Share failed: " + e.getMessage());
                    }
                });
            } catch (Exception e) {
                Log.e(TAG, "shareImage error", e);
                call.reject("Share failed: " + e.getMessage());
            }
        }).start();
    }

    @PluginMethod
    public void saveImage(PluginCall call) {
        String dataUrl = call.getString("dataUrl", "");
        String rawFilename = call.getString("filename", "direct-booth.png");

        if (dataUrl == null || dataUrl.isEmpty()) {
            call.reject("dataUrl is required");
            return;
        }

        new Thread(() -> {
            try {
                Context ctx = getContext();
                DecodedImage img = decodeDataUrl(dataUrl);
                String safeName = sanitizeFilename(rawFilename, img.extension);
                String savedUriStr;

                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    ContentResolver resolver = ctx.getContentResolver();
                    ContentValues values = new ContentValues();
                    values.put(MediaStore.Images.Media.DISPLAY_NAME, safeName);
                    values.put(MediaStore.Images.Media.MIME_TYPE, img.mimeType);
                    values.put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/" + GALLERY_ALBUM);
                    values.put(MediaStore.Images.Media.IS_PENDING, 1);

                    Uri collection = MediaStore.Images.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY);
                    Uri itemUri = resolver.insert(collection, values);
                    if (itemUri == null) {
                        throw new IllegalStateException("MediaStore insert returned null");
                    }
                    try (OutputStream os = resolver.openOutputStream(itemUri)) {
                        if (os == null) {
                            throw new IllegalStateException("Failed to open output stream");
                        }
                        os.write(img.bytes);
                        os.flush();
                    }
                    ContentValues doneValues = new ContentValues();
                    doneValues.put(MediaStore.Images.Media.IS_PENDING, 0);
                    resolver.update(itemUri, doneValues, null, null);
                    savedUriStr = itemUri.toString();
                } else {
                    File picturesDir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES);
                    File albumDir = new File(picturesDir, GALLERY_ALBUM);
                    if (!albumDir.exists()) {
                        //noinspection ResultOfMethodCallIgnored
                        albumDir.mkdirs();
                    }
                    File outFile = new File(albumDir, safeName);
                    try (FileOutputStream fos = new FileOutputStream(outFile)) {
                        fos.write(img.bytes);
                        fos.flush();
                    }
                    MediaScannerConnection.scanFile(
                            ctx,
                            new String[]{outFile.getAbsolutePath()},
                            new String[]{img.mimeType},
                            null
                    );
                    savedUriStr = Uri.fromFile(outFile).toString();
                }

                JSObject res = new JSObject();
                res.put("saved", true);
                res.put("uri", savedUriStr);
                res.put("filename", safeName);
                call.resolve(res);
            } catch (Exception e) {
                Log.e(TAG, "saveImage error", e);
                call.reject("Save failed: " + e.getMessage());
            }
        }).start();
    }
}
