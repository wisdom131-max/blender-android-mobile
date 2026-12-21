#!/usr/bin/env python3
"""Patch the Android activity: edge-to-edge insets and a real share sheet.

Two changes, both in BlenderActivity.java:

1. enterImmersive() gains the Android 11+ path. The legacy SYSTEM_UI_FLAG set
   still hides the bars, but without setDecorFitsSystemWindows(false) the native
   surface stops at the bar edges, which is the black strip at the bottom of the
   screen. The new path also cuts into the camera notch and asks for swipe-to-
   reveal bars.

2. openUrl("share:<path>") hands a file to Android's share sheet. Blender already
   calls openUrl from Python through wm.url_open, so no C++ or JNI change is
   needed: the add-on calls bpy.ops.wm.url_open(url="share:/path/to/file.mp4")
   and the chooser appears. The file is published through MediaStore, so no
   FileProvider dependency is required.

Idempotent: running twice changes nothing.
"""
import pathlib
import re
import sys

SRC = pathlib.Path(sys.argv[1])
ACTIVITY = SRC / "build_files/android/apk/app/src/main/java/org/blender/blender/BlenderActivity.java"

SHARE_METHOD = r'''
  /* ---------------------------------------------------------------------- */
  /* Share sheet.                                                            */
  /*                                                                         */
  /* openUrl("share:<path>") reaches here. The file is published into the     */
  /* media store first, because a plain file:// URI is refused by Android 7+  */
  /* and this app targets 34. MediaStore needs no extra dependency.          */
  /* ---------------------------------------------------------------------- */

  private static String shareMimeFor(String name) {
    String lower = name.toLowerCase();
    if (lower.endsWith(".mp4") || lower.endsWith(".m4v")) return "video/mp4";
    if (lower.endsWith(".webm")) return "video/webm";
    if (lower.endsWith(".mov")) return "video/quicktime";
    if (lower.endsWith(".png")) return "image/png";
    if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
    if (lower.endsWith(".glb") || lower.endsWith(".gltf")) return "model/gltf-binary";
    if (lower.endsWith(".obj")) return "model/obj";
    if (lower.endsWith(".stl")) return "model/stl";
    if (lower.endsWith(".blend")) return "application/octet-stream";
    return "application/octet-stream";
  }

  private void shareFile(String path) {
    try {
      File source = new File(path);
      if (!source.isFile() || source.length() == 0) {
        Log.w(TAG, "share: nothing at " + path);
        return;
      }
      String mime = shareMimeFor(source.getName());
      Uri collection;
      if (mime.startsWith("video/")) {
        collection = MediaStore.Video.Media.EXTERNAL_CONTENT_URI;
      }
      else if (mime.startsWith("image/")) {
        collection = MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
      }
      else {
        collection = MediaStore.Downloads.EXTERNAL_CONTENT_URI;
      }

      android.content.ContentValues values = new android.content.ContentValues();
      values.put(MediaStore.MediaColumns.DISPLAY_NAME, source.getName());
      values.put(MediaStore.MediaColumns.MIME_TYPE, mime);
      Uri target = getContentResolver().insert(collection, values);
      if (target == null) {
        Log.w(TAG, "share: media store refused the insert");
        return;
      }
      try (InputStream in = new java.io.FileInputStream(source);
           OutputStream out = getContentResolver().openOutputStream(target)) {
        if (out == null) {
          Log.w(TAG, "share: no output stream");
          return;
        }
        byte[] buffer = new byte[64 * 1024];
        int read;
        while ((read = in.read(buffer)) > 0) {
          out.write(buffer, 0, read);
        }
      }

      Intent share = new Intent(Intent.ACTION_SEND);
      share.setType(mime);
      share.putExtra(Intent.EXTRA_STREAM, target);
      share.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
      share.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
      startActivity(Intent.createChooser(share, "Share from Blender"));
    }
    catch (Exception ex) {
      Log.w(TAG, "share failed for " + path, ex);
    }
  }
'''

IMMERSIVE_NEW = r'''  private void enterImmersive() {
    View d = getWindow().getDecorView();
    /* Android 11+: the surface owns the whole screen and may cut into the notch.
     * Without setDecorFitsSystemWindows(false) the surface stops at the bar
     * edges, and that gap is the black strip along the bottom. */
    if (Build.VERSION.SDK_INT >= 30) {
      getWindow().setDecorFitsSystemWindows(false);
      android.view.WindowManager.LayoutParams attributes = getWindow().getAttributes();
      attributes.layoutInDisplayCutoutMode =
          android.view.WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
      getWindow().setAttributes(attributes);
      android.view.WindowInsetsController controller = getWindow().getInsetsController();
      if (controller != null) {
        controller.hide(android.view.WindowInsets.Type.systemBars());
        controller.setSystemBarsBehavior(
            android.view.WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
      }
    }
    /* Legacy flags stay: they are the whole story below API 30 and harmless above. */
    d.setSystemUiVisibility(
        View.SYSTEM_UI_FLAG_LAYOUT_STABLE
        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
        | View.SYSTEM_UI_FLAG_FULLSCREEN
        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
  }'''


def main():
    if not ACTIVITY.exists():
        print("  activity patch: BlenderActivity.java not found, skipped")
        return 0
    text = ACTIVITY.read_text(encoding="utf-8")
    original = text

    # 1. share branch inside openUrl
    if "shareFile(" not in text:
        marker = "  public boolean openUrl(String url) {\n    try {"
        branch = ('  public boolean openUrl(String url) {\n'
                  '    /* share:<path> hands a rendered file to the share sheet. */\n'
                  '    if (url != null && url.startsWith("share:")) {\n'
                  '      shareFile(url.substring("share:".length()));\n'
                  '      return true;\n'
                  '    }\n'
                  '    try {')
        if marker in text:
            text = text.replace(marker, branch, 1)
            print("  activity patch: openUrl share branch added")
        else:
            print("  activity patch: openUrl shape unexpected, share branch skipped")

        # 2. the method itself, inserted before the class's last closing brace
        end = text.rstrip().rfind("\n}")
        if end != -1:
            text = text[:end] + "\n" + SHARE_METHOD + text[end:]
            print("  activity patch: shareFile added")
    else:
        print("  activity patch: share already present")

    # 3. modern immersive path
    if "setDecorFitsSystemWindows" not in text:
        pattern = re.compile(r"  private void enterImmersive\(\) \{.*?\n  \}", re.S)
        if pattern.search(text):
            text = pattern.sub(IMMERSIVE_NEW, text, count=1)
            print("  activity patch: edge-to-edge insets applied")
        else:
            print("  activity patch: enterImmersive not matched, skipped")
    else:
        print("  activity patch: insets already applied")

    if text != original:
        ACTIVITY.write_text(text, encoding="utf-8")
    return 0


ROTATION_METHOD = r"""
  /* ---------------------------------------------------------------------- */
  /* Orientation handler.                                                    */
  /*                                                                         */
  /* The manifest declares orientation and screenSize in configChanges, so    */
  /* the activity survives a rotation. What does not survive on its own is    */
  /* the edge-to-edge layout: the insets and the input view keep the size     */
  /* they had before the turn, which is the black strip and the dead touch    */
  /* area people hit when they rotate mid-stroke. This is the piece           */
  /* Prisma3D's OrientationHandler exists for: rebuild the surface at the new */
  /* dimensions instead of keeping the old buffer.                            */
  /* ---------------------------------------------------------------------- */

  @Override
  public void onConfigurationChanged(android.content.res.Configuration config) {
    super.onConfigurationChanged(config);
    /* Bars and cutout handling again: rotation clears them on some devices. */
    enterImmersive();
    View decor = getWindow().getDecorView();
    /* Force the decor back to the full display, so a stale measurement from   */
    /* the previous orientation cannot keep the old buffer size.               */
    decor.setLayoutParams(new ViewGroup.LayoutParams(
        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    if (inputView != null) {
      inputView.requestLayout();
    }
    decor.requestApplyInsets();
    decor.postInvalidate();
  }
"""


BACK_OLD = """  public boolean dispatchKeyEvent(KeyEvent event) {
    if (forwardHardwareKey(event)) {
      return true;
    }
    return super.dispatchKeyEvent(event);
  }"""

BACK_NEW = """  public boolean dispatchKeyEvent(KeyEvent event) {
    /* Back is the only way out of a menu, a popup or a maximised panel on a
     * phone, and Blender closes those with Escape. Hand Back to Blender as
     * Escape so the phone's own navigation behaves like it does everywhere
     * else, instead of dropping the press on the floor. */
    if (event.getKeyCode() == KeyEvent.KEYCODE_BACK) {
      if (event.getAction() == KeyEvent.ACTION_DOWN) {
        sendEscape();
      }
      return true;
    }
    if (forwardHardwareKey(event)) {
      return true;
    }
    return super.dispatchKeyEvent(event);
  }

  /* Escape, twice, as a real key pair so Blender sees a complete press. */
  private void sendEscape() {
    final long now = SystemClock.uptimeMillis();
    forwardHardwareKey(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_ESCAPE, 0));
    forwardHardwareKey(new KeyEvent(now, now, KeyEvent.ACTION_UP, KeyEvent.KEYCODE_ESCAPE, 0));
  }"""


def patch_back_key():
    text = ACTIVITY.read_text(encoding="utf-8")
    if "sendEscape()" in text:
        print("  activity patch: back key already mapped")
        return
    if BACK_OLD not in text:
        print("  activity patch: back key anchor missing, skipped")
        return
    text = text.replace(BACK_OLD, BACK_NEW, 1)
    if "import android.os.SystemClock;" not in text:
        text = text.replace("import android.os.Bundle;",
                            "import android.os.Bundle;\nimport android.os.SystemClock;", 1)
    ACTIVITY.write_text(text, encoding="utf-8")
    print("  activity patch: back key mapped to Escape")


WAKE_METHOD = """
  /* ---------------------------------------------------------------------- */
  /* Keep the phone awake while Blender is on screen.                        */
  /*                                                                         */
  /* Termux holds a partial wake lock so a long job keeps running; a render   */
  /* or a simulation needs the same. The lock is held only while the app is   */
  /* in front, so it costs nothing in the background and needs no            */
  /* notification. KEEP_SCREEN_ON additionally stops the display dimming      */
  /* during a long render, which the partial lock alone does not do.          */
  /* ---------------------------------------------------------------------- */
  private PowerManager.WakeLock wakeLock;
  private WifiManager.WifiLock wifiLock;

  private void acquireWakeLock() {
    try {
      if (wakeLock == null) {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "blender:work");
        wakeLock.setReferenceCounted(false);
      }
      if (!wakeLock.isHeld()) {
        wakeLock.acquire();
      }
      /* Termux holds a high performance Wi-Fi lock alongside the CPU one so a
       * download does not stall when the screen goes off. Same here. */
      if (wifiLock == null) {
        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "blender:download");
        wifiLock.setReferenceCounted(false);
      }
      if (!wifiLock.isHeld()) {
        wifiLock.acquire();
      }
    }
    catch (Throwable ignored) {
    }
  }

  private void releaseWakeLock() {
    try {
      if (wakeLock != null && wakeLock.isHeld()) {
        wakeLock.release();
      }
      if (wifiLock != null && wifiLock.isHeld()) {
        wifiLock.release();
      }
    }
    catch (Throwable ignored) {
    }
  }

  @Override
  protected void onResume() {
    super.onResume();
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    acquireWakeLock();
  }

  @Override
  protected void onPause() {
    releaseWakeLock();
    super.onPause();
  }
"""


def patch_wakelock():
    text = ACTIVITY.read_text(encoding="utf-8")
    if "acquireWakeLock" in text:
        print("  activity patch: wake lock already present")
        return
    end = text.rstrip().rfind("\n}")
    if end == -1:
        print("  activity patch: class end not found, wake lock skipped")
        return
    text = text[:end] + "\n" + WAKE_METHOD + text[end:]
    for imp, anchor in (
        ("import android.content.Context;", "import android.os.Bundle;"),
        ("import android.os.PowerManager;", "import android.os.SystemClock;"),
        ("import android.view.WindowManager;", "import android.view.KeyEvent;"),
        ("import android.net.wifi.WifiManager;", "import android.os.Bundle;"),
    ):
        if imp not in text and anchor in text:
            text = text.replace(anchor, imp + "\n" + anchor, 1)
    ACTIVITY.write_text(text, encoding="utf-8")
    print("  activity patch: wake lock added")


def patch_rotation():
    text = ACTIVITY.read_text(encoding="utf-8")
    if "onConfigurationChanged" in text:
        print("  activity patch: rotation handler already present")
        return
    end = text.rstrip().rfind("\n}")
    if end == -1:
        print("  activity patch: class end not found, rotation skipped")
        return
    ACTIVITY.write_text(text[:end] + "\n" + ROTATION_METHOD + text[end:], encoding="utf-8")
    print("  activity patch: orientation handler added")


DIAG_ANCHOR = 'Os.setenv("LD_LIBRARY_PATH", getApplicationInfo().nativeLibraryDir, true);'
DIAG_CODE = (
    '/* Give the native Vulkan check somewhere to write its reason. A bug report\n'
    '     * caps logcat to a few thousand lines, so the app\'s own lines get dropped and\n'
    '     * the file is the only reliable record. */\n'
    '    try {\n'
    '      java.io.File diagDir = getExternalFilesDir(null);\n'
    '      if (diagDir != null) {\n'
    '        Os.setenv("BLENDER_ANDROID_DIAG_DIR", diagDir.getAbsolutePath(), true);\n'
    '      }\n'
    '    } catch (Throwable ignored) {\n'
    '    }\n'
    '    /* Android gives the process no usable HOME, so Blender resolves it to "/".\n'
    '     * bpy.utils.user_resource("DATAFILES") then returned "/", and installing a\n'
    '     * studio light, matcap or HDRI tried to copy into the filesystem root and\n'
    '     * failed with "Permission denied: /". Pin every user directory inside the\n'
    '     * app sandbox before Blender starts, which also fixes presets and autosave. */\n'
    '    try {\n'
    '      java.io.File files = getFilesDir();\n'
    '      if (files != null) {\n'
    '        String base = files.getAbsolutePath();\n'
    '        java.io.File config = new java.io.File(base, "config");\n'
    '        java.io.File datafiles = new java.io.File(base, "datafiles");\n'
    '        java.io.File scripts = new java.io.File(base, "scripts");\n'
    '        config.mkdirs();\n'
    '        datafiles.mkdirs();\n'
    '        scripts.mkdirs();\n'
    '        Os.setenv("HOME", base, true);\n'
    '        Os.setenv("XDG_CONFIG_HOME", config.getAbsolutePath(), true);\n'
    '        Os.setenv("BLENDER_USER_CONFIG", config.getAbsolutePath(), true);\n'
    '        Os.setenv("BLENDER_USER_DATAFILES", datafiles.getAbsolutePath(), true);\n'
    '        Os.setenv("BLENDER_USER_SCRIPTS", scripts.getAbsolutePath(), true);\n'
    '      }\n'
    '    } catch (Throwable ignored) {\n'
    '    }\n'
    '    ')


def patch_diag_dir():
    text = ACTIVITY.read_text(encoding="utf-8")
    if "BLENDER_USER_DATAFILES" in text:
        print("  activity patch: diag dir already exported")
        return
    if DIAG_ANCHOR not in text:
        print("  activity patch: diag anchor missing, skipped")
        return
    ACTIVITY.write_text(text.replace(DIAG_ANCHOR, DIAG_CODE + DIAG_ANCHOR, 1), encoding="utf-8")
    print("  activity patch: diag dir exported")


ACCESS_OLD = """    enterImmersive();
    requestAllFilesAccess();"""

ACCESS_NEW = """    enterImmersive();
    /* Never open the "All files access" screen during startup. It takes the
     * foreground away while Blender is still creating its window and GPU context,
     * and the native side then initialises with no window at all. Ask once, well
     * after the app is up, and only if the grant is still missing. */
    scheduleAllFilesAccessRequest();"""

ACCESS_METHOD = """
  /* One deferred, once-per-install request. The old code fired the Settings screen
   * from onCreate(), which stole focus from a starting Blender every single launch. */
  private void scheduleAllFilesAccessRequest() {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R || Environment.isExternalStorageManager()) {
      return;
    }
    android.content.SharedPreferences prefs = getPreferences(MODE_PRIVATE);
    if (prefs.getBoolean("all_files_asked", false)) {
      return;
    }
    prefs.edit().putBoolean("all_files_asked", true).apply();
    new android.os.Handler(getMainLooper()).postDelayed(new Runnable() {
      @Override public void run() {
        if (!Environment.isExternalStorageManager()) {
          requestAllFilesAccess();
        }
      }
    }, 20000);
  }
"""


def patch_all_files_access():
    text = ACTIVITY.read_text(encoding="utf-8")
    if "scheduleAllFilesAccessRequest" in text:
        print("  activity patch: all-files prompt already deferred")
        return
    if ACCESS_OLD not in text:
        print("  activity patch: all-files anchor missing, skipped")
        return
    text = text.replace(ACCESS_OLD, ACCESS_NEW, 1)
    anchor = "  private void requestAllFilesAccess() {"
    if anchor in text:
        text = text.replace(anchor, ACCESS_METHOD.strip("\n") + "\n\n" + anchor, 1)
    ACTIVITY.write_text(text, encoding="utf-8")
    print("  activity patch: all-files prompt deferred")


if __name__ == "__main__":
    rc = main()
    patch_rotation()
    patch_diag_dir()
    patch_all_files_access()
    patch_back_key()
    patch_wakelock()
    raise SystemExit(rc)
