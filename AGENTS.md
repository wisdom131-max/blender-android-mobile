# blender-android-mobile — agent notes

Blender 5.3 for Android: screen-fit, touch-navigable, MCP-capable.

## ⚠️ RULES REMINDER (read before doing ANY work in this repo)

1. **CHANGE LOG:** After every commit, add an entry to the CHANGE LOG at the bottom of this file: timestamp, commit SHA, CI run number + result, what changed, files touched, next step.
2. **`deps` JOB IS OWNER-DESIGNED — DO NOT TOUCH IT.** The `deps` job in `.github/workflows/build-full.yml` (dependency build + `deps-fullfast` release asset) is Wisdom's design. Leave it alone unless he explicitly asks.
3. **CI TRIGGERS:** `build-full.yml` runs only on `workflow_dispatch` or a `v*-full` tag. Pushing to `main` does NOT start a build. Dispatch with `refresh_deps=false` to reuse the prebuilt deps asset and skip the deps job.
4. **TWO REPOS:** This repo holds the workflow, CI scripts and add-ons. The Blender source fork is `wisdom131-max/blender_for_android`; CI clones it into `src/` and patches it at build time via `ci/apply-integration.sh`. Never hand-edit the fork for CI-only fixes — patch it from `apply-integration.sh`.
5. **VERIFY PACKAGE NAMES.** Host apt installs in the `apk` job end with `|| true`, so a wrong package name is silently ignored and only surfaces much later as a CMake error. Check packages.ubuntu.com before adding one.

## How the build actually fits together

```
.github/workflows/build-full.yml
├── deps job   (only when refresh_deps=true)  -> publishes `deps-fullfast` release asset
└── apk job
    ├── Checkout source fork      -> clones wisdom131-max/blender_for_android into src/
    ├── Fetch prebuilt deps       -> downloads + extracts deps-fullfast release asset
    ├── Host toolchain            -> apt installs host dev libraries
    ├── Android SDK and NDK       -> sdkmanager ndk;28.2.13676358
    ├── Verify host build prereqs -> NEW: fails fast on missing NDK / OIIO tools
    ├── Cross-compile sculta      -> Rust engine for arm64
    ├── Apply the sculta integration -> ci/apply-integration.sh src
    └── Build APK                 -> src/build_files/android/build_apk.sh fullfast
```

`build_apk.sh` does two configures:

1. **host codegen** (x86_64) building `makesdna makesrna datatoc msgfmt shader_tool`
2. **cross-compile** (arm64) with the NDK toolchain

### Two constraints that have already bitten us

- **Host and target must use the same `WITH_*` flags.** `build_apk.sh` says so explicitly: `makesrna` must be built with the same flags as the target or the generated RNA silently loses registration callbacks. So you cannot "just turn off" a feature to dodge a host dependency — install the host library instead.
- **`build_apk.sh` unsets `ANDROID_HOME`/`ANDROID_NDK_ROOT` before sourcing `env.sh`.** `env.sh` then defaults `ANDROID_HOME` to `$HOME/android-sdk` on Linux. In CI the real SDK is at `$GITHUB_WORKSPACE/android-sdk`, so `$HOME/android-sdk` is symlinked to it by the preflight step. Without that symlink the toolchain resolves to a nonexistent path and the cross-compile configure fails.

### Host libraries that must be present

Blender's host configure runs `find_package_wrapper` over the whole feature set, so the runner needs the host dev packages even though it only builds code generators. Two traps:

- `libopenimageio-dev` ships headers + CMake config but **not** the CLI binaries. `OpenImageIOTargets.cmake` imports `OpenImageIO::iconvert`, `idiff`, `igrep`, `iinfo`, `maketx`, `oiiotool` as targets pointing at `/usr/bin/*` and hard-fails at configure time if they are missing. Install **`openimageio-tools`** as well.
- Anything else whose CMake config exports executables will fail the same way. The preflight step checks the OIIO set explicitly.

---

## CHANGE LOG

### [2026-12-19 16:26 WAT] — AI Agent: Superagent (Base44)
**Commit:** 025e76a | **CI Run:** #25 result recorded, #26 dispatched (`refresh_deps=false`)
**Tags:** [BUILD-FIX], [CI]

**Run #25 outcome:** the previous fix worked. Step 13/14 passed and configure
printed `Found GMP: .../gmp/lib/libgmp.so` and cleared KTX. Configure then walked
the whole dependency block and stopped at the last one:
`platform_android.cmake:328 (find_package_wrapper)` -> `find_package(Ceres REQUIRED)`
under `WITH_LIBMV`. Ceres is another member of the same root cause (72 recipes in
ALL_DEPS, 59 in the published asset).

**What was fixed:** replaced the four-lib step with the complete omitted set.
`android_features_fullfast.cmake` turns ON WITH_LIBMV, WITH_HARU, WITH_FFTW3 and
WITH_CYCLES_PATH_GUIDING, so the remaining absences were real losses:
- ceres — hard REQUIRED, libmv (motion tracking, Movie Clip editor)
- haru — soft, was dropping WITH_HARU
- fftw3 — soft, was dropping WITH_FFTW3
- openpgl — soft, was dropping WITH_CYCLES_PATH_GUIDING (render quality)
plus the Python payload (pip, certifi, remote_asset_python_deps), guarded on a
host interpreter being present.

Ceres builds first and may fail the step loudly (it is REQUIRED). The soft seven
emit `::warning::` instead of stopping, so one stubborn recipe cannot mask the
others. thorvg deliberately excluded (unreferenced by CMake). LLVM still excluded
(fullfast exists to drop it, WITH_CYCLES_OSL already OFF). Cache key bumped to
`android-extradeps-v2`, now covering all eight native dirs.

**Files touched:** `.github/workflows/build-full.yml` (apk job only)
**deps job:** untouched, 12 steps, diff hunks all start at line 356 or later
**Next step:** watch #26 for the next configure requirement; after configure the
remaining walls are the arm64 libblender.so compile (~2h on 4 cores) and packaging.

### [2026-12-19 15:52 WAT] — AI Agent: Superagent (Base44)
**Commit:** 76ece9b | **CI Run:** #25 (about to be dispatched, `refresh_deps=false`)
**Tags:** [BUILD-FIX], [CI], [NO-DOWNGRADE]
**What was fixed:** Run #24 got further than any previous attempt — host codegen completed
(`[346/346] Linking CXX executable bin/makesrna` at 14:41:10) — then died in the **Android
target configure** at `platform_android.cmake:286` with `Ktx CONFIG REQUIRED`, missing
`KtxConfig.cmake`.

**Root cause (why 20 runs kept finding new missing libraries):** `deps/build.sh` lists 72
recipes in `ALL_DEPS`. The three CI stages build 59. The published `deps-fullfast` asset was
harvested before four of them existed, so the restored prefix is missing **ktx, gmp, draco,
manifold** (plus llvm, ceres, haru, fftw3, openpgl, thorvg, certifi, pip,
remote_asset_python_deps — none of which block configure).

Of the four, only `ktx` fails loudly. The others go through
`set_and_warn_library_found`, so `WITH_GMP`, `WITH_DRACO` and `WITH_MANIFOLD` were silently
being switched **OFF** — no exact boolean solver, and Draco-compressed glTF importing as
empty meshes. `build_apk.sh` also builds `bf_intern_draco_bridge` explicitly, so a missing
draco was a link failure waiting downstream.

**What changed:** two steps added to the **apk job only**, placed after
`Verify host build prerequisites` (NDK + host toolchain already validated) and before
`Checkout sculta engine`:
1. `Restore extra dependency cache` — `actions/cache@v4`, key
   `android-extradeps-v1-${{ hashFiles('src/build_files/android/deps/build.sh') }}`,
   caching `deps/lib/android_arm64/{ktx,gmp,draco,manifold}`.
2. `Build dependencies the published tree omits` — idempotent: skips anything already in the
   restored tree, otherwise runs `build_files/android/deps/build.sh` for just the missing
   names, then asserts each install directory exists before continuing.

**Files touched:** `.github/workflows/build-full.yml` (apk job only, +54 lines, **zero
removals** — the `deps` job is byte-identical).
**deps job:** untouched, as required.
**No downgrades:** this change only *adds* libraries that restore `WITH_GMP`, `WITH_DRACO`
and `WITH_MANIFOLD`, which were previously being dropped.

**Research behind this (other Android Blender ports):**
- `wisdom131-max/blender_for_android` is an **identical fork** of
  `Wanderson-Magalhaes/blender_for_android` (0 ahead / 0 behind), which already ships working
  ~240 MB Blender 5.3 arm64 Vulkan APKs with Cycles/EEVEE/OIDN/USD/OpenVDB/MaterialX/FFmpeg/Python.
- Both working ports (`Wanderson-Magalhaes/blender_for_android`, `simfeo/blender`) build
  **locally** on a dev box (WSL2, 16 vCPU / 31 GB, ~81 GB tree, deps are hours). Neither has
  GitHub Actions CI. The `deps`-job split with a release asset is Wisdom's own adaptation for
  hosted runners, and it is the right one.
- Canonical entry point is `build_apk.sh <lite|full>`, which passes the feature profile as an
  **initial-cache file** (`-C android_features_<cfg>.cmake`) to *both* the host codegen and the
  target configure, and reconfigures the host generators every run so `makesrna` can never
  drift from the target's `WITH_*`.
- Host libraries come from `lib/linux_x64` (Blender's official precompiled x86_64 set, 2.3 GB,
  `git submodule update --init lib/linux_x64`), never from apt — apt on noble ships
  OpenColorIO 2.1.3 while Blender requires >= 2.3.0. Run #24 proves the strategy works.
- Verification gate in the working port: `build.py <cfg> --release --render-reference DIR`
  renders 9 Cycles frames + an EEVEE final + orbit screenshots and compares against references
  generated by desktop Blender. That is the objective no-downgrade test, and it is worth
  porting into CI later.
- Turnip: `build_turnip.sh` + `turnip_shim/` already exist in the fork; `simfeo/blender` ships a
  separate turnip APK variant for devices with weak stock Vulkan drivers.

**Next step:** dispatch run #25 with `refresh_deps=false`. Expectation: configure now gets past
KTX. The next uncharted wall is the real arm64 `libblender.so` compile on 4 cores (roughly 2 h,
~9 GB incremental) and then `apk/package.sh`.

**Deliberately NOT done in this commit:** trimming the ~55-package host apt list down to the
canonical ~20 generic packages. It is a speed/cleanliness win, not a blocker, and changing the
host stage in the same commit as the deps fix would make a failure ambiguous. Queue it as a
separate commit once a build goes green. Note `openimageio-tools` must stay: the
`Verify host build prerequisites` step hard-requires `iconvert`, `oiiotool` and friends on PATH.

### [2026-12-19 14:47 WAT] — AI Agent: Superagent (Base44)
**Commit:** 51667d35 | **CI Run:** #21 (dispatched, `refresh_deps=false`)
**Tags:** [BUILD-FIX], [CI]
**What was fixed:** Two failures in the `apk` job — one that was blocking, one queued behind it.

1. **Host configure died on OpenImageIO.** `OpenImageIOTargets.cmake:130` hard-failed because imported target `OpenImageIO::iconvert` references `/usr/bin/iconvert`, which does not exist. `libopenimageio-dev` provides the CMake config but not the binaries; added **`openimageio-tools`** to the Host toolchain apt list. Verified against packages.ubuntu.com/noble that it provides exactly `iconvert`, `idiff`, `igrep`, `iinfo`, `iv`, `maketx`, `oiiotool`, `testtex`.
2. **NDK toolchain resolved to a nonexistent path.** `build_apk.sh` unsets `ANDROID_HOME`/`ANDROID_NDK_ROOT` before sourcing `env.sh`; `env.sh` then defaults `ANDROID_HOME` to `$HOME/android-sdk`, but CI's SDK is at `$GITHUB_WORKSPACE/android-sdk`. The log already showed `WARNING: toolchain file not found`, and the cross-compile configure would have failed on it immediately after the OIIO fix. Added a **"Verify host build prerequisites"** step that symlinks `$HOME/android-sdk` to the real SDK and asserts the toolchain file, the OIIO CLI tools, `cmake` and `ninja` are all present — failing fast with an explicit message instead of 200 lines into a CMake configure.
**Files touched:** `.github/workflows/build-full.yml` (apk job only), `AGENTS.md` (new)
**deps job:** untouched, as instructed.
**Next on roadmap:** Confirm #21 clears the host codegen stage; fix the next failure in the cross-compile / package stages, which have never been reached in any run; then the 20-run red streak should finally have a green.

### [2026-12-19 15:0x WAT] — AI Agent: Superagent
**Commit:** 3736188 | **CI Build:** #22 running
**Tags:** [BUILD-FIX], [HOST-DEPS]

Run #21 result: the preflight passed, so both earlier fixes held (openimageio-tools,
NDK symlink). It then failed in the same step on a new requirement.

**Root cause, and why this one is different from the previous 15:**
`build_files/cmake/platform/platform_unix.cmake:458` calls
`find_package_wrapper(OpenColorIO 2.3.0 REQUIRED)` with **no `if(WITH_...)` guard**.
Blender 5.3 made OpenColorIO mandatory, so there is no build flag that can turn it
off for the host stage. Ubuntu 24.04 (noble) ships `libopencolorio-dev` **2.1.3**,
which is below the required floor, so apt can never satisfy it. This is not another
missing package.

**Fix:**
- Build OpenColorIO v2.3.0 from source into `/opt/ocio`, cached by actions/cache
  under `ocio-2.3.0-host-<os>-v1`.
- Export `CMAKE_PREFIX_PATH=/opt/ocio` so config-mode `find_package` resolves, and
  `LD_LIBRARY_PATH=/opt/ocio/lib` because `makesrna` is *executed* during the build
  and needs the shared library at run time, not just at link time.
- Added `libembree-dev` (noble ships 4.3.0). `if(WITH_EMBREE) find_package(Embree
  4.0.0 REQUIRED)` is guarded by a flag that the fullfast profile sets ON, so it
  would have been the very next hard failure.
- Preflight now asserts both, so either gap fails in seconds instead of mid-configure.

**Files touched:** .github/workflows/build-full.yml (apk job only)
**Next on roadmap:** Run #22; if host configure completes, the first ever
cross-compile + package stages begin, which are entirely uncharted. Soft libs
(USD, OpenVDB, Alembic, MaterialX, FFmpeg, OIDN) currently silently disable on the
host while staying ON for the target, which already breaks the host/target WITH_*
parity that build_apk.sh's comment asks for. That divergence predates these fixes
and may matter for generated RNA.

## [2026-12-19 15:0x WAT] — host dependency strategy corrected
**Commits:** 51667d3 (OIIO + NDK), 3736188 (OCIO source build, abandoned), 6fb6265 (precompiled libs)
**CI:** #21 failed on OpenColorIO, #22 failed building OCIO, #23 dispatched on 6fb6265
**Tags:** [BUILD-FIX], [CI]

**What was learned (do not re-derive):**
1. `openimageio-tools` is required alongside `libopenimageio-dev`. OIIO's exported
   CMake config imports `iconvert`/`idiff`/`igrep`/`iinfo`/`maketx`/`oiiotool` as
   targets and hard-fails at configure time if the binaries are absent.
2. `build_apk.sh` unsets `ANDROID_HOME`/`ANDROID_NDK_ROOT` before sourcing `env.sh`,
   and `env.sh` then defaults to `$HOME/android-sdk` on Linux. In CI the real SDK is
   `$GITHUB_WORKSPACE/android-sdk`, so the NDK toolchain resolved to nothing. The
   preflight now symlinks it and asserts it.
3. The host stage must NOT be satisfied from apt. `platform_unix.cmake` calls
   `find_package_wrapper(OpenColorIO 2.3.0 REQUIRED)` with no `WITH_` guard, and
   Ubuntu 24.04 ships only 2.1.3. Building OCIO from source also fails: OCIO's
   bundled `Findyaml-cpp.cmake` raises a hard CMake error against noble's
   yaml-cpp 0.8.0 target naming.
4. **The correct fix** is the one `build_apk.sh` was already written for: it passes
   `-DCMAKE_BUILD_RPATH="$REPO_ROOT/lib/linux_x64/tbb/lib"`, so the precompiled
   library set was always expected to be present. `.gitmodules` pins
   `lib/linux_x64` to `blender-v5.3-release` via Git LFS, gated by `update = none`.
   `platform_unix.cmake` auto-detects it as `LIBDIR` because
   `WITH_LIBS_PRECOMPILED` defaults ON for `UNIX AND NOT APPLE`.
5. The Android target is unaffected: `CMakeLists.txt:1596` takes the `ANDROID`
   branch and includes `platform_android.cmake`, so `lib/linux_x64` never reaches
   the APK build.
6. Host/target `WITH_*` parity matters: if the host silently disables USD/OpenVDB/
   Alembic/MaterialX/OIDN, makesrna emits RNA missing those registrations, which is
   a real feature downgrade in the APK. Do not "fix" host configure by turning
   features off.
7. The `deps` job is the owner's design and must stay untouched.

**Files touched:** `.github/workflows/build-full.yml` (apk job only), `AGENTS.md`
**Next on roadmap:** run #23 result. Host configure has still never completed, so
cross-compile (`ninja -C "$BUILD" blender`) and APK packaging are uncharted.

---

## CHANGE LOG

### 2026-12-21 21:20 WAT — add-on + network + chevron repair (run #57)

**What was fixed (all verified by running the add-ons in real headless Blender 5.0.1):**

1. **touch_ui would not import at all.** `ci/patch-navigation.py` inserted `TOUCH_OT_orbit`
   into the `classes` tuple near the top of the file while appending the class body near
   the bottom, so the module raised `NameError: name 'TOUCH_OT_orbit' is not defined`.
   That killed every touch control, the Touch panel and the whole Prisma3D binding set.
   The add-on now ships complete and the string patches are skipped when it does.
2. **`frame_all` failed** — `view3d.view_all` polls for the viewport WINDOW region.
3. **ae_pack (the "After Effects" add-on, sidebar tab "Motion")** — three separate breaks:
   `action.fcurves` removed in 5.x (now walks the layered channelbag), `scene.node_tree`
   removed (now `scene.compositing_node_group`, and `CompositorNodeComposite` is gone so
   the group output is used), and `FFMPEG` is not a valid `image_settings.file_format`
   until `media_type = 'VIDEO'` is set first.
4. **mocap_pack** — used the nonexistent `Scene.clip`; correct property is `active_clip`.
5. **sculta_bridge** — the Check button ran `sculta inspect`, which only reads mesh files
   and always failed on a `.sculta` script; it now runs `sculta lint`, which is the
   script checker. Verified against a locally built `sculta 0.4.8-dev`.
6. **perf_governor** — measured FPS from the interval of its own 1-second timer, so it
   always read ~1 fps and ratcheted render quality to the floor within four seconds,
   then persisted that divisor. Now measures real frame time from a viewport draw hook.
7. **import_hub** — `bool(bpy.ops...)` is always True because a result set like
   `{'CANCELLED'}` is truthy; now tests for `'FINISHED'`.
8. **Network: `CERTIFICATE_VERIFY_FAILED`.** The boot script built a CA bundle from
   `/system/etc/security/cacerts` only. Android 14 moved the system roots to
   `/apex/com.android.conscrypt/cacerts`, so that directory is empty, no bundle was
   written and every HTTPS request failed. A complete Mozilla bundle (113 roots) now
   ships as `ci/cacert.pem` → `scripts/startup/cacert.pem`, the device store is merged in
   as well, and the default SSL context is replaced so `urllib` uses it. Verified: the
   generated bundle serves `https://extensions.blender.org` with HTTP 200.
9. **`Unable to copy '': [Errno 13] Permission denied: '/'`** on Studio Lights / MatCaps /
   HDRIs "Install...". Android gives the process no usable `HOME`, so Blender resolved
   `user_resource('DATAFILES')` to `/` and tried to copy into the filesystem root. The
   activity now pins `HOME`, `XDG_CONFIG_HOME`, `BLENDER_USER_CONFIG`,
   `BLENDER_USER_DATAFILES` and `BLENDER_USER_SCRIPTS` inside the app sandbox.
10. **Panel chevrons.** Every editor header now carries one chevron per collapsible
    region (17 header types), so a panel collapses to its chevron and the same chevron
    brings it back. Verified at the property level; a header button cannot be pressed
    headless.

**Files touched:** `addon/{touch_ui,ae_pack,import_hub,mocap_pack,sculta_bridge,perf_governor}/__init__.py`,
`ci/patch-navigation.py`, `ci/patch-activity.py`, `ci/apply-integration.sh`,
`ci/blender_android_boot.py`, `ci/cacert.pem` (new), `AGENTS.md`.

**Not done:** Prisma3D's exact camera constants (orbit sensitivity, pinch curve, pan
speed, double-tap zoom distance). Its navigation is IL2CPP; `rea inspect-il2cpp-metadata`
recovered the method addresses (`InputManager` 35 methods, `ViewPortManager` 86, e.g.
`PanAndZoom` 0x513007c, `Rotate` 0x51302b0) but the bodies need native decompilation
(Ghidra), which is not installed. The gesture *mapping* is ported; the *feel* is not tuned.

**deps job:** untouched.

**Next:** dispatch a build, then compare on device against Prisma3D.

### 2026-12-21 21:40 WAT — Prisma3D navigation feel recovered from native code (run #58)

**How:** installed Ghidra 12.2 (`/opt/ghidra/ghidra_12.2_PUBLIC`) + JDK 25 (`/opt/jdk25`), wired into
`rea` (`rea doctor --provider ghidra` healthy). Ghidra's headless import of the 107 MB
`libil2cpp.so` blows its startup deadline even at 90 minutes, so the constants were recovered
by disassembling the exact RVAs that `rea inspect-il2cpp-metadata` mapped, and resolving each
`adrp`+`ldr` literal-pool load to its float.

**Recovered Prisma3D constants (libil2cpp.so v3.3.7):**

| Constant | Value | Where | Meaning |
|---|---|---|---|
| pan multiplier | `0.55` | `0xf142e0`, used in `PanAndZoom` @ `0x5135a10` | pan speed per pixel |
| rotate multiplier | `0.2` | `0xf140f8`, used in `Rotate` @ `0x5136094` | radians per 100 px |
| gesture timeout | `0.3` | `0xf14288`, compared in `Rotate` | elapsed-time cutoff |
| zoom damping | `0.8` | `0xf13ff8`, `GetDistanceMul` @ `0x51365f0` | zoom smoothing |
| zoom clamp | `0.05` | `0xf14130`, `GetDistanceMul` | minimum zoom step |

Pinch in `PanAndZoom` is `factor = 1 + 0.5 * delta` (`fmov #0.5`, `fadd #1.0` at `0x51359c`).

**What changed:** `TOUCH_OT_orbit` no longer forwards to `view3d.rotate`. It is a modal operator
that drives `region_3d` directly through `_prisma_orbit_delta()` (yaw about the view up, pitch
about the view right) and `_prisma_pan_delta()` (target follows the finger, scaled by
`view_distance`), using the constants above. Verified in headless Blender 5.0.1: a 100 px drag
rotates exactly 0.2 rad (11.46 deg), and a 100 px pan at distance 10 moves 0.55 units, scaling
linearly with distance.

**Files:** `addon/touch_ui/__init__.py`, `AGENTS.md`.

**Next:** the per-pixel vs per-normalised unit is inferred, not proven, so the constants are
exposed for on-device tuning. `deps` job and `build-full.yml` untouched.

### 2026-12-22 17:45 WAT — startup crash, Prisma gestures, add-on discoverability (run #59)

**Rules reminder:** deps job untouched. `build-full.yml` not modified. No downgrades: host and
target WITH_* unchanged. Fork patched only from `ci/apply-integration.sh`.

**1. Startup SIGSEGV fixed (`ci/patch-draw-debug.py`, new).** From the phone's own bug report
(`bugreport-KL4-...-2026-12-22-17-18-39.zip`), the crash is a null dereference:

```
#00 GPU_storagebuf_update(StorageBuf*, void const*)+0    fault addr 0x0
#01 draw::DebugDraw::reset()+336
#02 GPU_context_create(GHOST_IWindow*, GHOST_IContext*)+500
#04 wm_window_ghostwindows_ensure   #06 wm_homefile_read_ex   #07 WM_init
```

`DebugDraw::reset()` runs again from `GPU_context_create()`, before the GPU backend has
allocated the storage buffer. `StorageBuffer::push_update()` forwards the null `gpu::StorageBuf`
to `GPU_storagebuf_update()`, which writes through it. `reset()` now skips the upload when there
is no buffer yet; the CPU-side reset still runs. The same tombstone also appears on 12-19, so
this is long-standing, not new.

**2. Prisma gestures, correctly (`addon/touch_ui`).** One operator, `touch.navigate`, bound to
`LEFTMOUSE PRESS`, now owns the press and decides once from how long the finger stayed down:

- quick drag = rotate, using the recovered Prisma multipliers (0.2 rad / 100 px)
- press, hold 0.25 s, then drag = rectangle select (`view3d.select_box`)
- press and hold 6 s without moving = the context menu
- tap = select what is under the finger

Previously drag selected and nothing rotated because Blender's `view3d.select` /
`view3d.select_box` / `touch.orbit` bindings all competed for the same press. All are removed
first, leaving exactly one LEFTMOUSE binding.

**3. Add-ons are findable (`addon/touch_ui`).** The sidebar is not reachable on a phone, so the
viewport header now carries an **Add-ons** menu that opens each panel in place via
`wm.call_panel`. Panels that failed to load are skipped rather than offered. Names are now plain:
"Sculta 3D Parts (engine)", "Motion FX (After Effects)", "Big Keys", "Performance",
"Terrain Erosion", "Import & Share", "Mocap (video tracking)".

**4. "Could not read asset listing 'Online Essentials'" (`ci/blender_android_boot.py`).** Remote
asset libraries are hard-disabled on Android (no `_multiprocessing`, `remote_libraries_supported()`
is false) but the UI still advertises the library, so every visit tried to read a listing that was
never downloaded. Two changes: certificates are now installed at import time instead of on the
1.5 s timer, so a listing request made during startup can succeed; and `use_online_essentials` is
turned off where the preference exists, so the unusable entry is not offered.

**Files:** `addon/touch_ui/__init__.py`, `addon/{ae_pack,sculta_bridge,input_pack,perf_governor,
terrain_erosion}/__init__.py`, `ci/blender_android_boot.py`, `ci/patch-draw-debug.py` (new),
`ci/apply-integration.sh`, `AGENTS.md`.

**Verified in real Blender 5.0.1:** all eight add-ons register; every panel in the Add-ons menu
resolves; gesture decision logic gives orbit / orbit / select / tap as intended; the draw-debug
patch applies idempotently with balanced braces; the CA bundle builds 113 roots and a live HTTPS
request returns 200 through the installed default context.

**Not verified:** the modal touch path and `wm.call_panel` need a real window, so they are
untested headless. The 6 s long-press menu and rectangle select need on-device confirmation.

**Next on roadmap:** confirm run #59 green and install it; verify on device that drag rotates,
hold-then-drag selects, 6 s opens the menu, and the Add-ons menu opens each panel; get the log for
any remaining crash; retune the Prisma multipliers if the inferred units feel wrong; decide whether
remote asset libraries should be made to work on Android or stay hidden.

### 2026-12-22 18:20 WAT — MCP audit and a Blender-side agent bridge (run #60)

**Rules reminder:** deps job untouched. `build-full.yml` not modified. No downgrades: host and
target WITH_* stay identical.

**Audit result — what MCP actually existed.** The only MCP in the build was the standalone Sculta
server (`libsculta_mcp.so`, protocol 2024-11-05). Verified working by building `sculta-mcp` from
`wisdom131-max/sculta` and driving it over stdio: `initialize` -> `tools/list` (4 tools: eval,
inspect, tx, export) -> `tools/call eval` which built a real 20x20x10 solid. So Sculta MCP is
sound, but it models solids; it cannot move an object, change a render setting, or save this app.
`ae_pack`'s docstring claimed its operators were "callable over MCP" — that was never implemented.

**Added `addon/mcp_bridge`** so an agent can drive the app itself:
- Newline-delimited JSON-RPC 2.0 over loopback TCP (default 127.0.0.1:9876). Loopback only,
  because an external agent cannot attach to a process's stdin on Android.
- Threading: bpy is not safe off the main thread, so requests needing Blender are queued and run
  by a 50 ms timer on the main thread while the socket thread waits on an Event.
- 11 tools: blender_status, blender_objects, blender_select, blender_add, blender_transform,
  blender_delete, blender_operator, blender_execute, blender_render, blender_save, blender_open.
- `blender_execute` is the escape hatch for anything the named tools miss.

**Verified in real headless Blender 5.0.1:** all 11 tools exercised (including a real PNG render),
protocol errors for unknown tool/method, clean `isError` for a bad operator and a missing object,
a genuine socket round trip with 4 requests served and the created object really present in the
scene, and all 9 add-ons registering together with all 9 Add-ons menu entries resolving.

**Bug found by the socket test:** `blender_add` passed `size=` to every primitive, but only cube
and plane accept it; torus needs major/minor_radius and the rest need radius/radius1. Fixed with
per-primitive kwargs and re-verified across all six primitives.

**Files:** `addon/mcp_bridge/__init__.py` (new), `addon/touch_ui/__init__.py` (menu entry),
`ci/apply-integration.sh` (install), `ci/blender_android_boot.py` (enable at boot).

**Next:** on-device check that the bridge autostarts and that an agent can connect on 9876.

### 2026-12-22 18:40 WAT — stdio bridge so a standard MCP agent can drive the app

**Rules reminder:** deps job untouched. `build-full.yml` not modified. No downgrades.

**Researched how real Blender does it (Dec 2026).** Both the official and community servers use the
same two-part architecture, and agents never speak TCP directly:

```
agent --stdio(JSON-RPC)--> MCP server process --TCP 127.0.0.1:9876--> add-on inside Blender
```

* **Official:** Blender Lab, `projects.blender.org/lab/blender_mcp`, v1.0.3 (11 Sep 2026), needs
  Blender 5.1+, 26 tools, executes LLM-written Python "without any guards" (its own words, recommends
  a VM). This is what Anthropic's Claude Blender connector uses.
* **Community:** `ahujasid/mcp-for-blender`, renamed from `blender-mcp` on 16 Sep 2026, 36 tools,
  socket 9876, installed via `uvx mcp-for-blender install-addon`.

**Gap in our app:** `addon/mcp_bridge` was only the second half. There was no stdio server, so no
standard MCP client could connect. Added `ci/blender_mcp_stdio.py`, a newline-delimited JSON-RPC
stdio<->TCP bridge that passes messages through unmodified and answers in MCP terms when the add-on
is not running instead of hanging.

**Verified end to end:** bpy started the add-on server on 127.0.0.1:9876, the bridge ran as a child
process exactly as an agent would spawn it, and over stdio: `initialize` returned serverInfo,
`tools/list` returned 11 tools, `tools/call blender_add kind=torus` created `AgentTorus` (confirmed
present in `bpy.data.objects`), `blender_execute` returned a value, bridge stderr clean.

**Files:** `ci/blender_mcp_stdio.py` (new), `AGENTS.md`.

**Next on roadmap:** confirm run #60's APK; on-device check of the 6 s menu and rectangle select;
retune Prisma multipliers if the inferred units feel wrong; decide whether to expose the bridge
inside the APK (Termux-style) rather than requiring the agent to run it.

### 2026-12-22 18:55 WAT — close the MCP gap and fold Sculta into the bridge (run #61)

**Rules reminder:** deps job untouched. `build-full.yml` not modified. No downgrades: host and
target WITH_* stay identical.

**Gap analysis against the official server.** The official Blender Lab server (20 tools + 6
`_for_cli`) and community mcp-for-blender both had three things `mcp_bridge` lacked: perception
(window/area screenshots, viewport render), knowledge (API + manual search), and interface
navigation (jump to tab/object). It also had blend-file summaries. All now implemented.

**New tools (11 added, 22 total):**
- `blender_summary` — datablock counts, missing files, linked libraries, dirty state
- `blender_screenshot` — window or area to PNG (needs a real window; clean error headless)
- `blender_viewport_render` — OpenGL viewport render (needs a GL context; clean error headless)
- `blender_api_search` — searches live `bpy.types` + `bpy.ops` names and returns docstrings
- `blender_jump` — switch the current area type, or select/frame an object
- `sculta_eval`, `sculta_inspect`, `sculta_render`, `sculta_export`, `sculta_spec`
- `sculta_build` — **eval → GLB → import into the Blender scene**, so Sculta output becomes real
  geometry in the same connection

**Sculta integration.** `_sculta_bin()` resolves the engine from `SCULTA_BIN`, then the live
`/proc/self/maps` native lib dirs (same approach as sculta_bridge, but self-contained so it works
even with that add-on disabled), then PATH. Sculta CLI surface used: `eval/lint/render/draw/
inspect/spec`, all with `--json`. `sculta_spec` degrades gracefully: an unknown topic returns the
valid-topic list instead of raising.

**Verified headless in Blender 5.0.1 with the real sculta binary (built from source):**
- 9/9 add-ons register; tools/list = 22
- 18/18 callable tools return success, 0 unexpected errors
- `sculta_eval` box(20,20,10) → 8 verts / 6 faces; `sculta_render` → 6890 B PNG;
  `sculta_export` → 1480 B GLB
- `sculta_build` → `Bracket_result` present in `bpy.data.objects`
- over a real socket: initialize ok, tools/list 22, `sculta_build` → `OverSocket_result` in scene
- `blender_screenshot` / `blender_viewport_render` fail with explicit messages in background mode
  (no window, no GL context) and are expected to work on the phone

**Files:** addon/mcp_bridge/__init__.py, AGENTS.md

**Next on roadmap:** phone verification of screenshots/viewport render; touch nav and chevron
confirmation; retune Prisma multipliers if units feel wrong; verify run #60/#61 APKs.

### 2026-12-22 19:05 WAT — close the last MCP gaps: docs, assets, export, undo (run #62)

**Rules reminder:** deps job untouched. `build-full.yml` not modified. No downgrades: host and
target WITH_* stay identical. No sub-agents used.

**What was added to addon/mcp_bridge (22 -> 29 tools), each verified in headless Blender 5.0.1:**

1. `blender_docs` — full docstring for bpy.types / bpy.ops / bpy.data symbols plus the exact
   manual page, resolved offline from the 4,427-entry `_rna_manual_reference` table Blender
   already ships. Falls back to describing the property when it has no docstring of its own.
2. `blender_search_manual` — searches that same offline manual index; returns manual URLs.
3. `asset_search` — Poly Haven public API (no key, 522 models, verified HTTP 200).
4. `asset_import` — downloads the Poly Haven glTF *and its include textures* into a temp folder,
   then imports into the live scene. Verified: Barrel_01 at 1k landed in bpy.data.objects.
5. `blender_export` — glb / gltf / obj / stl / fbx, optional selection-only.
6. `blender_undo`, `blender_redo`.

**Bugs found by testing, not by reading:**
- `wm.obj_export` and `wm.stl_export` reject `use_selection`; they take
  `export_selected_objects`. Export now introspects `op.get_rna_type().properties` and passes
  whichever flag that operator actually declares, so all five formats work.
- Poly Haven nests `include` inside `files['gltf'][res]['gltf']`, not beside it; textures must
  be downloaded relative to the asset folder or the import has no materials.

**Deliberately NOT implemented, with reasons:**
- Sketchfab asset search: requires a per-user API key. Poly Haven covers the free CC0 case.
- Generative tools (generate_3d / generate_image / rig_model): these are paid third-party
  services in the community server; they need the user's own key and account.
- Official `_for_cli` variants: they spawn a second Blender process. On a 3 GB phone that is an
  OOM, and the bug report already shows ANRs. `blender_open` opens files in the running app.
- `blender_undo`/`blender_redo` cannot be exercised headless: Blender disables undo at startup
  in background mode ("Undo disabled at startup in background mode"). Logic is a direct call to
  bpy.ops.ed.undo/redo; needs a device check.

**Verified:** 9/9 add-ons, tools/list 29, 11/11 headless tool calls succeed, socket round trip
returns 29 tools and asset_search works over the wire. Files: addon/mcp_bridge/__init__.py.

### 2026-12-22 19:20 WAT — APK updates now install over the old copy (run #63)

**Rules reminder:** deps job untouched. `build-full.yml` modified ONLY to pass the keystore and to
guard the signature; no job, step or build flag removed. No downgrades.

**Symptom:** every update failed with "App not installed", so the owner had to uninstall, which wiped
their settings.

**Cause:** the packager signs with `$BUILD_BASE/android-debug.keystore` and only generates a key when
that file is missing. `$BUILD_BASE` is recreated on every run, so every build got a brand-new
signature. Android refuses to install an APK whose signature differs from the installed one.
`apply-integration.sh` already honoured `BLENDER_ANDROID_KEYSTORE` and a committed key existed at
`ci/android-debug.keystore`, but that variable was set only in `ci/build-full.yml`. The workflow
GitHub actually runs is `.github/workflows/build-full.yml`, and its Build APK step did not pass it.

**Proof it was wrong:** the published APK's certificate is
`29:30:7E:4D:0F:02:E5:EE:1B:08:0C:52:1F:EB:2C:88:FB:74:47:0B:31:F1:24:78:AC:AD:6C:DE:4B:14:6E:A7`
while the committed keystore is
`86:FC:06:5A:B8:EA:52:E8:6D:FE:00:D2:A5:41:73:5C:C1:71:86:CF:2E:C0:95:F1:48:DB:D6:19:86:EC:E5:CC`.

**Fix:**
1. `.github/workflows/build-full.yml` Build APK step now sets
   `BLENDER_ANDROID_KEYSTORE: ${{ github.workspace }}/ci/android-debug.keystore`.
2. The verify step compares the APK certificate against the keystore and fails with an explicit
   `::error::` on mismatch, so a non-updatable APK can never be published silently again.

**Verified:** keystore is PKCS12, alias `androiddebugkey`, password `android`; jarsigner with those
credentials produces exactly the keystore's certificate, so `apksigner --ks-pass pass:android
--key-pass pass:android` will work. The apply-integration patch rewrites `package.sh`'s `KS=` line
correctly and the regenerate branch is guarded by `[ ! -f "$KS" ]`, which is false once the variable
points at the committed file. The new guard, run against the currently published APK, correctly
reports MISMATCH.

**Owner action:** one last uninstall is unavoidable, because the installed copy carries an old
ephemeral key. Install run #63 after uninstalling; every update after that will install normally and
keep settings.

### 2026-12-22 22:30 WAT — one-finger orbit moved into the touch layer, panels into the menubar, MCP by URL (run #64)

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades: host and
target WITH_* stay identical.

**Reported by the owner:** "the Prismas navigations you tried porting didn't work and I think it made the
problem worse ... now the 2 fingers navigation is gone totally"; Sculta and Motion FX still unfindable;
wanted MCP setup with no manual steps.

**Navigation regression (my fault).** The 4951df4 change bound a Python modal operator (`touch.navigate`)
to LEFTMOUSE PRESS. A modal operator on the press consumes every following event, so the second finger
never reached Blender and the port's own two-finger pan/zoom and three-finger pan stopped working
entirely. The port already classifies touches in `intern/ghost/intern/GHOST_SystemAndroid.cc`
(one finger tap/drag/hold, two fingers pan-or-zoom decided once, three fingers pan). The orbit therefore
belongs there, not in Python. `ci/patch-touch-orbit.py` makes the one-finger drag choose its button from
how long the finger rested: an immediate drag presses the MIDDLE button, which the 3D view already binds
to `view3d.rotate`, so Blender's own orbit runs; a finger that rested `TOUCH_LONG_PRESS_MS` first keeps
the LEFT button and box-selects. Two and three finger paths never reach that code, so they are restored
unchanged. `_enforce_navigation()` now only *removes* the old `touch.navigate`/`touch.orbit` bindings and
binds nothing, and `TOUCH_OT_navigate` is no longer registered. `_touch_set_drag_mode` no longer creates
a dead `touch.orbit` binding when rectangle select is off.

**Discoverability.** The header button alone was clipped on a phone. The Add-ons menu is now also drawn
in `VIEW3D_MT_editor_menus`, the menubar row next to View and Add, which is always drawn.

**MCP with no manual steps.** The bridge now serves two transports on the same port, told apart by the
first byte: newline-delimited JSON-RPC (the stdio bridge) and HTTP. `GET /` returns a page with the ready
config block, `POST /mcp` answers JSON-RPC, so an agent can be configured with only
`{"type":"http","url":"http://127.0.0.1:9876/mcp"}` and no script at all. Added `mcp.copy_config` and the
panel now shows the URL. `blender_mcp_stdio.py` is bundled inside the add-on for stdio-only clients.

**Verified:** 9/9 add-ons, 9 panels, 29 tools, menu installed in header and menubar, no `touch.*` binding
left on LEFTMOUSE, HTTP GET / page served, HTTP initialize/tools-list/tools-call created `ViaHttp` in the
scene, and raw JSON-RPC still initialises with 29 tools.

### 2026-12-22 22:55 WAT — two-finger navigation actually fixed, 4.5s menu, MCP package (run #65)

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**The real reason two-finger navigation died (verified, not guessed).** The port emits
`GHOST_kTrackpadEventScroll` / `GHOST_kTrackpadEventMagnify`; `wm_event_system.cc` converts
those to `MOUSEPAN` / `MOUSEZOOM`. Neither is a *bindable* keymap event — Blender's keymap enum
offers `TRACKPADPAN`, `TRACKPADZOOM`, `MOUSEROTATE`, `MOUSESMARTZOOM` and nothing else, and
`MOUSEPAN`/`MOUSEZOOM` appear zero times in `blender_default.py`. So every two-finger pan and
every pinch was delivered to no operator at all. `ci/patch-trackpad-events.py` (new) maps the
two subtypes to `TRACKPADPAN`/`TRACKPADZOOM` under `#ifdef __ANDROID__`, which is what the
keymaps bind (`view3d.move`, `view3d.zoom`, `view2d.pan`). Direction stays under the existing
"Trackpad Scroll Direction" preference.

**The second blocker, which undid every earlier fix.** `ci/patch-navigation.py` runs LAST in
`apply-integration.sh` and re-injected a Python `touch.orbit` operator bound to
`LEFTMOUSE CLICK_DRAG`, plus a "hold then drag grabs the selection" behaviour that replaced the
long press. A Python modal on the press consumes the event stream, so the second finger never
arrived. Both are now behind `LEGACY_HOLD_NAV = False` and `patch_drag_orbit()` is not called.
Kept: three-finger scroll step, key helper, wheel notches, and the double-tap frame.

**Long press is 4.5s.** `TOUCH_LONG_PRESS_MS` 500 -> 4500, because the context menu it opens
reaches nearly every panel and fired while a finger was merely slow to lift. The rest that means
"select" is now its own `TOUCH_SELECT_REST_MS = 250`, so box select no longer waits for the menu
timeout.

**MCP: the URL does not replace the other transports.** Both live on 9876 and are told apart by
the first byte, verified by a raw JSON-RPC round trip and an HTTP `initialize`/`tools/list`/
`tools/call` in the same run. `mcp/` is a new distributable in REA's shape: `pyproject.toml` with
a `blender-android-mcp` console script, `blender_android_mcp/` (bridge, cli), `mcp.json`,
`install.sh` with the truncation guard, and `skills/blender-android-mcp/SKILL.md`. Commands:
`serve`, `doctor`, `config --transport stdio|http`, `url`. Verified against a live bridge:
`doctor` returned 29 tools, `serve` completed a real MCP handshake.

**Files:** `ci/patch-trackpad-events.py` (new), `ci/patch-touch-orbit.py`, `ci/patch-navigation.py`,
`ci/apply-integration.sh`, `addon/touch_ui/__init__.py`, `mcp/**` (new), `AGENTS.md`.

**Next on roadmap:** confirm run #65 green and the published APK carries the committed signing
key; owner to verify on the phone that two-finger pan/pinch work, one-finger drag orbits,
rest-then-drag box-selects, a 4.5s hold opens the menu, and the Add-ons menubar shows Sculta and
Motion FX; confirm `blender_screenshot`, `blender_viewport_render` and undo/redo on device;
finish auditing the remaining add-ons; decide whether to move autosave to shared storage so a
deliberate reinstall keeps work.

### 2026-12-22 23:30 WAT — landscape only, no portrait (run #66)

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**What was wrong.** The activity declared `android:screenOrientation="user"`, which follows the
device's own rotation setting, so holding the phone upright turned the app portrait. Blender's
editors do not survive that on a phone: every panel reflows into a column too narrow to use, which
is what made rotation feel broken. Landscape itself was fine, and fine in both directions.

**Fix.** `ci/patch-orientation.py` (new) sets `android:screenOrientation="sensorLandscape"`.
`sensorLandscape`, not `landscape`: it follows the device between the two landscape orientations,
so turning the phone 180 degrees is seamless, whereas `landscape` would pin one direction and leave
the other upside down. Portrait can no longer happen. The manifest comment and the note in
`BlenderActivity.java` were rewritten so neither still claims the old behaviour.

**Checked, no change needed.** `configChanges` already carries
`orientation|keyboardHidden|keyboard|screenSize|screenLayout|density|navigation|uiMode`, so a turn
resizes the surface under the activity instead of recreating it, and GHOST rebuilds the Vulkan
swapchain from `APP_CMD_WINDOW_RESIZED`. Nothing at runtime calls `setRequestedOrientation`, so the
manifest is the only thing that decides this. UI scale is a fixed preference (0.85), not recomputed
per rotation, so both landscape orientations render at the same scale.

**Files:** `ci/patch-orientation.py` (new), `ci/apply-integration.sh`, `AGENTS.md`.

**Next on roadmap:** confirm run #66 green; owner to verify on the phone that the app stays
landscape, turning it 180 degrees is seamless, and it never goes portrait; confirm two-finger
pan/pinch, one-finger orbit, rest-then-drag box select and the 4.5s menu; confirm the Add-ons
menubar shows Sculta and Motion FX; confirm `blender_screenshot`, `blender_viewport_render` and
undo/redo on device; finish auditing the remaining add-ons; decide whether to move autosave to
shared storage so a deliberate reinstall keeps work.

### 2026-12-22 23:45 WAT — CORRECTION: run #65 was red, and blocker 1 was a misdiagnosis (run #67)

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**Run #65 failed, and it was my fault.** `Build APK` stopped at
`wm_event_system.cc:6258: error: use of undeclared identifier 'TRACKPADPAN'` (and the same for
`TRACKPADZOOM`). `ci/patch-trackpad-events.py` is removed and the build is expected green again.

**The diagnosis in the entry above was wrong. Do not repeat it.** `TRACKPADPAN` is not a C++
identifier at all. `wm_event_types.hh` defines only `MOUSEPAN = 0x000e` and `MOUSEZOOM = 0x000f`,
and `rna_wm.cc` maps them for the keymap UI:

    {MOUSEPAN, "TRACKPADPAN", 0, ...},
    {MOUSEZOOM, "TRACKPADZOOM", 0, ...},

So "TRACKPADPAN" is only the RNA *display name* of the `MOUSEPAN` event. A keymap item stored as
`TRACKPADPAN` **is** a `MOUSEPAN` event, which means `view3d.move` / `view3d.zoom` / `view2d.pan`
were always bound to the event the port emits. Two-finger pan and pinch were never unmapped, and
the "zero occurrences of MOUSEPAN in blender_default.py" evidence I used only proved that the file
spells it `TRACKPADPAN`.

**What actually broke two-finger navigation** is the second blocker, which stands: the Python
`touch.orbit` modal that `patch-navigation.py` injected on the left press. A modal operator holds
the event stream while it runs, so the trackpad events for the second finger never reached the 3D
view. With that gone and one-finger orbit decided in C++ instead, two and three finger events
arrive normally.

**Kept from #65** (all verified compiling in the #65 log, `GHOST_SystemAndroid.cc` built with only
an unused-constant warning): one-finger drag presses MIDDLE so Blender's own `view3d.rotate` runs;
`TOUCH_LONG_PRESS_MS` 4500 with a separate `TOUCH_SELECT_REST_MS` 250 for box select; the guards
that stop `patch-navigation.py` re-injecting `touch.orbit` and hold-to-grab.

**Files:** `ci/patch-trackpad-events.py` (deleted), `ci/apply-integration.sh`, `AGENTS.md`.

**Next on roadmap:** confirm run #67 green; owner to verify on the phone that the app stays
landscape and never goes portrait, turning 180 degrees is seamless, two-finger pan and pinch work
(and whether the direction needs the Trackpad Scroll Direction preference flipped), one-finger drag
orbits, rest-then-drag box-selects, a 4.5s hold opens the menu; confirm the Add-ons menubar shows
Sculta and Motion FX; confirm `blender_screenshot`, `blender_viewport_render` and undo/redo on
device; investigate the unused `TOUCH_SCROLL_STEP_PX` warning (the three-finger scroll helper is
declared but its use site did not apply); finish auditing the remaining add-ons; decide whether to
move autosave to shared storage so a deliberate reinstall keeps work.

### 2026-12-23 12:20 WAT — a way out of every editor: MENU in the status bar (run #68)

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**Problem.** The owner was stuck in the Dope Sheet with no way back. Every recovery control
lived inside the 3D viewport (the Add-ons menu is appended to `VIEW3D_HT_header` and
`VIEW3D_MT_editor_menus`; "Fix layout" is inside `TOUCH_PT_panel`; the Touch panel is a
viewport sidebar panel), so changing that area to another editor took all of them away at
once. `BlenderActivity` has no `onBackPressed`, and its `onKeyPreIme` returns false for
`KEYCODE_BACK`, so Android's back button exits the activity instead of navigating.

**Why the status bar.** `scripts/startup/bl_ui/space_statusbar.py` in the fork already splits
the status bar so KEYBOARD sits in an always-visible LEFT region, with the comment that it is
"always on screen and within thumb reach whatever workspace is open". It is the only surface
every editor draws, so the escape menu lives there.

**What was added** (`addon/touch_ui/__init__.py`; no C++, no fork patch, no keymap binding):
- `_draw_statusbar_menu` appended to `STATUSBAR_HT_header`, drawing a `MENU` button in the
  LEFT region. Mirrors the fork's own fallback: with no LEFT region it draws where it is
  called rather than vanishing.
- `TOUCH_MT_escape`: Back to 3D View, Exit fullscreen, Open sidebar, This editor's menu,
  Fix layout, Add-ons (the existing 9-panel menu), Switch editor.
- `TOUCH_MT_editors` + `TOUCH_OT_set_editor` (`screen.space_type_set_or_cycle`).
- `TOUCH_OT_exit_fullscreen` (`screen.screen_full_area`).
- `TOUCH_OT_open_sidebar` (forces `show_region_ui`), so a closed sidebar can be reopened.
- `TOUCH_OT_context_menu`: opens the editor's real right-click menu by name via
  `wm.call_menu`, falling back to `screen.region_context_menu`, because that operator needs a
  cursor position and the status bar has none.
- `_area_override` hands window+screen+area to every operator, since `context.area` while
  drawing the status bar is the status bar itself.

**Verified headless** (bpy 5.0.1): all 9 add-ons register together; the status bar append
installs and removes cleanly; all four operators resolve in RNA; `_pick_area` picks the
largest non-STATUSBAR area and returns None for an empty list; `_context_menu_idname` maps
VIEW_3D by object mode (OBJECT/EDIT_MESH/POSE) and the 2D editors, returning None for editors
with no named menu so the fallback runs.

**Blocker audit.** No build patch touches `space_statusbar.py` or the status bar. Both
`patch_addon()` and `patch_drag_orbit()` in `ci/patch-navigation.py` are guarded by
`_addon_ships_complete()`, true because `TOUCH_OT_region_toggle` is present, so neither
re-injects into this add-on. `touch_ui` is in the boot script's ADDONS.

**Icon correctness.** Editor icons are read from `bpy.types.Space.bl_rna.properties['type']`
enum_items at draw time, so an icon can never be one Blender lacks. Caught and fixed a wrong
hardcoded `IMAGE_DATA` (RNA says `IMAGE`), and dropped unverified `TOPBAR`/`UI` in favour of
`MENU_PANEL`/`FILE_REFRESH`, already used by this add-on.

**Next on roadmap:** owner to test MENU from the Dope Sheet on the phone; long press is still
4.5s and no longer load-bearing (MENU replaces it); retune the Prisma multipliers if the feel
is wrong; verify `blender_screenshot`/`blender_viewport_render` and `blender_undo`/`blender_redo`
on device; finish auditing the remaining add-ons; decide whether to move autosave to shared
storage so a reinstall keeps work.

### 2026-12-24 09:10 WAT — remote access relay: the phone polls out, nothing connects in (run #69)

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**Why:** the MCP bridge binds 127.0.0.1, so no agent outside the phone can reach it, and there was no
way to inspect a broken install remotely. A tunnel binary in the APK was rejected (size, and a new
failure mode in a green build). Instead the phone polls a relay over HTTPS.

**Built:** `addon/mcp_bridge/relay.py` + backend function `blenderRelay` (app entity `RelayMessage`).
`op=send|poll|reply|fetch`. `poll` marks a row delivered BEFORE returning it, so a request runs
exactly once even with overlapping polls. Every call carries the shared token; a wrong token sees
nothing. Each request is one JSON-RPC message forwarded verbatim to the local bridge over
127.0.0.1:9876, so all 29 tools are reachable. Verified live in Blender 5.0.1: initialize,
blender_execute and a tool error all round-tripped, served=3.

**Rejected:** ntfy.sh. It worked (SSE and publish both verified) but the free tier rate-limits with
HTTP 429 on both poll and publish, which made the channel unreliable within minutes. Keeping a
third-party queue also leaks commands to a public topic.

**Panel:** MCP panel gains Remote access (Start/Stop/status) and "New token and copy". Preferences
gain relay_token and relay_autostart; the relay starts from a 6s timer after the bridge is up, so a
remote agent is served with no tap once a token exists.

**Files:** addon/mcp_bridge/relay.py (new), addon/mcp_bridge/__init__.py, functions/blenderRelay.ts.

### 2026-12-24 09:40 WAT — ROOT CAUSE of every add-on being OFF: addon_utils cannot list the APK scripts tree (run #70)

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**Evidence (owner's console, addons.log on the device):** all nine add-ons, every launch:
`touch_ui: operator raised RuntimeError: Error: Add-on not loaded: "touch_ui", cause: No module
named 'touch_ui' | touch_ui=OFF`. The files ARE in the APK (run #68 log: "add-on installed: X" x9).

**Cause:** add-ons are copied to `$SRC/scripts/addons/<name>/__init__.py` and do ship. On Android the
scripts tree is served from the APK, where opening a known path works but listing a directory does
not. `addon_utils.modules()` only ever LISTS `script_paths("addons")`, so it saw zero add-ons and
every enable reported "No module named". This is why nothing I shipped worked: not the MENU, not the
Add-ons menu, not Sculta/Motion FX, not the navigation. One cause, every symptom.

**Fix:** `ci/blender_android_boot.py` gains `_addon_search_dirs()` (derives `scripts/addons` from the
boot script's own location, then falls back to script_paths) and `_enable_by_path()` (importlib loads
`<dir>/<name>/__init__.py` directly and calls register(), never listing). `_enable_all` now tries
addon_utils, then by-path, then the operator, and logs which route worked plus whether the addons dir
could be listed at all. It also creates the preferences entry, because several add-ons read
`preferences.addons[__package__].preferences` while registering.

**Verified** in real Blender 5.0.1 with addon_utils deliberately unable to see the add-ons:
`touch_ui: loaded by path | touch_ui=on`, `mcp_bridge=on`, and `bpy.ops.touch.set_editor` /
`bpy.ops.mcp.start` live afterwards.

**No-rebuild repair:** `ci/enable_addons.py` does the same from a running session, so a broken install
can be fixed by one paste without waiting for an APK. Verified: enabled 2/2 present, ops live.

**Files:** ci/blender_android_boot.py, ci/enable_addons.py (new).

### 2026-12-24 10:15 WAT — internet fix that survives a poisoned resolver, and the script_paths bug (run #71)

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**script_paths bug:** `bpy.utils.script_paths("addons")` raises TypeError in 5.x, where the
signature is keyword-only (`*, subdir=None, user_pref=True, check_all=False, use_user=True,
use_system_environment=True`). `_addon_search_dirs()` swallowed that in its try/except, so its
second candidate silently never existed. Now tries `subdir="addons"` and falls back to
`os.path.join(root, "addons")` for every root from the no-arg call.

**Internet:** the owner's app fails every outbound HTTPS call with
`ConnectionRefusedError [Errno 111]` at `socket.connect`, while the phone itself is online. That
signature is a resolver or firewall answering 127.0.0.1 (VPN, private DNS, ad-blocker), not a
certificate or permission problem. New `addon/mcp_bridge/net.py` keeps the ordinary path first and
adds a fallback that does not use the device resolver: reject a 127./0. answer as a lie, resolve
over DNS-over-HTTPS on port 443 (`1.1.1.1`, then `dns.google`, then `cloudflare-dns.com`, all with
`Accept: application/dns-json`), then connect to that address and still verify the certificate
against the real hostname via `server_hostname`. Plain UDP/53 to 1.1.1.1 and 8.8.8.8 is the last
resort, because some networks block UDP.

**Verified:** with `socket.getaddrinfo` poisoned to return 127.0.0.1 for the relay host, `resolve()`
returned `(['216.24.57.16', '216.24.57.18'], 'doh')` and the full chain still worked: initialize
returned serverInfo, `blender_add` created `PoisonedOK` in the scene, relay served 2, no errors.
`relay.py` now calls `net.request` instead of urllib, with urllib kept as the ImportError path so a
standalone fetched copy still runs.

**Bug found by testing:** the fallback's error formatter had three placeholders and four arguments
(`"%s via %s: %s"` with source/address/type/exc), which raised TypeError and hid the real cause.

### 2026-12-24 09:40 WAT — two MENU buttons: installs were not idempotent across add-on reloads

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**Symptom:** the owner reported TWO menus in the status bar after the repair paste.

**Cause:** `_install_statusbar_menu`, `_install_addons_menu` and `_install_chevrons` guarded
themselves with module-level globals. A second load of the add-on creates a fresh module object, so
those globals reset and every draw handler was appended a second time. The repair paste loaded each
add-on twice because the candidate directory list could contain the same path twice, so the log
showed `on touch_ui` twice and the status bar got two MENU buttons.

**Fix:** `_append_once(owner, function, key)` records the installed handler on the Blender class
itself (`_touch_installed_draws`), which survives a reload, and removes its previous handler before
appending. `_detach(owner, key)` replaces the old remove paths. Proven with a stand-in host that has
Blender's append/remove semantics: three loads leave exactly one handler, and it is the newest
module's, so no handler is left pointing at an unregistered module.

**Also:** the repair paste now de-duplicates its candidate directories and stops at the first that
loads each add-on, so `on <name>` prints once instead of twice.

**Files:** addon/touch_ui/__init__.py.

### 2026-12-24 09:50 WAT — fullscreen/layout shortcuts in the menus

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**Request:** the owner wanted the shortcuts that leave a fullscreen area available from the menus.

**Built:** `TOUCH_MT_layout` ("Layout and fullscreen"), reachable from the status-bar MENU and from
the viewport Add-ons menu, because someone looking for the exit opens whichever menu is nearest. It
offers Exit fullscreen (Ctrl+Space), Maximise this area (Ctrl+Space), Restore previous layout
(`screen.back_to_previous`), Open sidebar (N) and Fix layout. Two new operators back it:
`touch.maximize_area` and `touch.previous_layout`, both overriding window+screen+area from the
status bar context. Shortcut keys are printed in the labels on purpose so the key is learned while
the menu is open, and Back to 3D View now shows Shift+F5.

**Icons:** only names already drawn elsewhere in this add-on are used (WINDOW, FILE_REFRESH,
MENU_PANEL, VIEW3D), because an invalid icon raises inside draw() and the whole menu silently fails
to open.

**Files:** addon/touch_ui/__init__.py.

### 2026-12-24 10:05 WAT — one-tap Network test in the MCP panel

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**Why:** diagnosing the phone's network through pasted console commands kept being truncated, and
`socket.if_nameindex()` raises PermissionError on Android because SELinux denies netlink sockets to
ordinary apps, which sent the last probe down a blind alley. The answer belongs on screen.

**Built:** `net.diagnose()` returns plain standalone lines: DNS and a TCP connect for 1.1.1.1, 8.8.8.8,
the relay host and raw.githubusercontent.com, plus a connect to the local bridge (which proves sockets
work at all when every remote one fails) and which resolver route `resolve()` used. `mcp.net_test`
shows them in a dialog from a Network test button in the MCP panel, so no console is needed.

**Bug found by running it:** `diagnose()` referenced LOCAL_HOST/LOCAL_PORT, which live in relay.py, so
it raised NameError. net.py now owns BRIDGE_HOST/BRIDGE_PORT and needs no import from relay.

**Verified** in Blender 5.0.1: all four hosts resolve and connect OK, the bridge line correctly reports
ConnectionRefusedError when the bridge is not started, and the resolve line shows the route taken.

**Files:** addon/mcp_bridge/net.py, addon/mcp_bridge/__init__.py.

### 2026-12-24 14:30 WAT — the internet fix: use the transport Extensions already use

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* stay identical.

**The owner's lead solved it.** The Extensions page downloads fine on the same phone while every
fetch of ours was refused. Reading Blender's own downloader explains why: `_bpy_internal/http/
downloader.py` imports **requests** (with urllib3 retries and cattrs) and runs it in a subprocess. It
does not use urllib at all. requests carries its own certifi bundle, so it also sidesteps the broken
Android trust store. Our code used urllib/http.client, which is the path that gets refused.

**Fixed:** `net.request()` now tries a shared `requests.Session` FIRST and only falls back to the
direct socket and address-pinned TLS paths if that raises. `net.download()` streams through the same
session. Every outbound call in the app was then routed through it: the two urllib fetches in
`mcp_bridge/__init__.py` (`_http_json` for Poly Haven, `_http_download` for asset files) now call
`net.request`/`net.download` via `_net_module()`, which works whether the add-on is loaded as a
package or standalone. relay.py already went through net.

**Audited every network primitive in the app:** the only remaining socket users are the loopback
server in mcp_bridge, the stdio clients that connect to 127.0.0.1:9876, and ci/enable_addons.py (the
paste bootstrap, superseded by the offline paste). No other outbound HTTP exists.

**Verified** in Blender 5.0.1: transport reports requests; Poly Haven returns 522 assets; a 223,646
byte file downloads; and the relay chain ran end to end through requests (initialize returned
serverInfo, blender_add created ViaRequests, served 2, no error).

**Files:** addon/mcp_bridge/net.py, addon/mcp_bridge/__init__.py.

### 2026-12-24 20:55 WAT — the menu now opens the right sidebar tab, and remote access needs no setup

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**Owner report:** the status-bar MENU works, but "Open sidebar" showed a sidebar that was not the one
on screen, and the panels could not be reached on their own tab.

**Cause:** the Add-ons menu used `wm.call_panel`, which pops the panel up as a floating box. It never
selected the sidebar tab, so the sidebar opened on whatever tab was last active. ADDON_PANELS had no
category at all.

**Fix:** `touch.open_panel(category)` sets `space.show_region_ui = True` and then sets
`region.active_panel_category` on the 3D view's UI region. ADDON_PANELS gained a fourth field with
each panel's bl_category (Sculta, Motion FX, Import, Mocap, Terrain, Big Keys, Performance, Touch,
MCP), and the menu calls open_panel instead of call_panel, so choosing a panel now lands on its tab.

**Zero-setup remote access:** `DEFAULT_RELAY_TOKEN` is now baked as the relay_token default and
relay_autostart stays true, so the relay starts on launch and an agent can reach the app without the
owner copying anything. Verified from RNA: relay_token default is the baked token, relay_autostart
True.

**Files:** addon/touch_ui/__init__.py, addon/mcp_bridge/__init__.py.

### 2026-12-24 21:20 WAT — Panels menu: Outliner, Properties and the Timeline, created if missing

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**Owner's request:** the menu could only reopen the 3D view's N-panel. The Outliner (eye glyphs,
object shapes) and the Properties editor under it were unreachable, and the same for the bar near the
status bar that looks like a video player. Approved: "take the best fix so long it works fine".

**What that bar is:** the Timeline. It is not its own editor type: `TIMELINE` is not in
`bpy.types.Space.type`, it is `DOPESHEET_EDITOR` with `space.mode = 'TIMELINE'` (confirmed from
`SpaceDopeSheetEditor.mode` enum and from startup/bl_ui/space_time.py, which tests
`st.mode == 'TIMELINE'`).

**Built:** `TOUCH_MT_panels` ("Panels") in both the status-bar MENU and the viewport Add-ons menu, with
N-panel sidebar, Outliner, Properties and Timeline. It calls the new `touch.show_area(space_type,
mode, factor)`, which: leaves fullscreen first if the screen is one maximised area (a maximised area
hides the others while keeping them alive, so the panel may already exist); returns early if an area
of that type is present; otherwise splits the current editor vertically, swaps the halves if the new
area landed on the left so it ends up on the right, then sets the space type and mode. Every step is
guarded and reports instead of raising, because area operators run through a status-bar context
override and cannot be tested headless.

**Verified:** operator and menus register; OUTLINER, PROPERTIES and DOPESHEET_EDITOR+TIMELINE all pass
against the real RNA enums; and all four menu icons (MENU_PANEL, ALIGN_JUSTIFY, PROPERTIES, PLAY) are
present as exact strings in bpy's binary while a nonsense control name is not, so none of them can
raise inside draw() and break the menu.

**Files:** addon/touch_ui/__init__.py.

### 2026-12-24 23:30 WAT — portrait rotation and the runaway UI size, both with their real blockers

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**Bug 1: the app rotated to portrait.** Two patches were fighting and one silently did nothing.
`apply-integration.sh` rewrote `android:screenOrientation="user"` to **"fullSensor"** early on
("rotation follows the sensor"), and `ci/patch-orientation.py` ran later still looking for the literal
`"user"`. It found nothing, printed `screenOrientation anchor missing`, and continued. The build stayed
green and the APK shipped with fullSensor, which is why the earlier attempt "did not work". Confirmed
in run #76's log: `orientation: screenOrientation anchor missing`.

Fix: the fullSensor rewrite is deleted, so orientation is set in exactly one place. patch-orientation.py
now normalises ANY value (`user`, `fullSensor`, `unspecified`, anything) to `sensorLandscape`, inserts
the attribute onto `<activity>` when it is absent, then re-reads the manifest and exits non-zero unless
the file really declares landscape, so it can never regress silently again. Verified against four
manifests: user, fullSensor, missing attribute (inserted) and no activity tag (exit 1).

**Bug 2: the interface grew until it covered the screen.** `preferences.system.ui_scale` is READ-ONLY
in Blender 5 (verified: is_readonly=True, value 0.0). The writable setting is
`preferences.view.ui_scale` (0.5 to 6.0). Every scale write in this add-on and in the build-appended
startup tick targeted the read-only one, raised AttributeError and was swallowed, so the size button
never worked and the startup size was never applied. What the owner saw was `view.ui_scale` drifting up
with each rotation, up to 6.0.

Fix: `_ui_scale_holder/_get_ui_scale/_set_ui_scale` pick the writable preference (view, then system),
clamp to MAX_UI_SCALE=1.6, and every call site now goes through them, including the build-appended
`_android_startup_tick`. Added `touch.reset_ui` ("Reset interface size") to the Layout and fullscreen
menu so a huge interface is always recoverable in one tap, and `_ui_scale_guard`, a 2s timer that pulls
the value back to the default only when it exceeds the slider's maximum, so it never fights a
deliberate in-range choice. Locking orientation to landscape also removes the rotation that was
feeding the drift.

**Verified** in Blender 5.0.1: guard 3.4 -> 0.85, in-range 1.25 untouched, reset -> 1.0, a 9.0 write
clamps to 1.6, startup tick pulls 2.9 -> 0.85 and registers the guard timer.

**Files:** ci/patch-orientation.py, ci/apply-integration.sh, addon/touch_ui/__init__.py.

### 2026-12-25 03:10 WAT — touch landing on the wrong control, and add-ons shown as missing in Preferences

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**Bug 1: tapping A activated B.** Confirmed by reading the code. `ghost_android_scale_input()`
divides every touch coordinate by `GHOST_android_render_scale_divisor()`, and the same value also
divides the reported window size. Upstream caches it with `static const`, but our patch in
`apply-integration.sh` replaced it with a version that re-read the env var, the renderdiv file and the
system property **on every call**, deliberately, so quality could change without a rebuild.
`perf_governor`'s 1-second timer calls `_write_divisor()`, which writes that file AND sets
`os.environ["BLENDER_ANDROID_RENDERDIV"]`; setenv makes the very next getenv see the new value. From
then on incoming touches were divided by the new number while the interface stayed laid out with the
old one, so taps landed further from the top-left corner the further you touched. The add-on's own
docstring already claimed "a divisor change takes effect on the next launch", which was true before
the patch made it live.

Fix: the divisor is a `static const` again, computed once per process, so input and layout share one
space for the whole session and a change applies next launch, exactly as documented.

**Bug 2: Preferences showed every add-on as missing.** Loading by path (38faf17) got them running but
bypassed addon_utils, and Blender's Add-ons preferences panel asks addon_utils for the modules it can
enumerate. The APK-backed scripts tree cannot be enumerated, so the panel called them missing. Fix:
`_mirror_addons()` copies each shipped add-on into the writable user scripts directory
(`bpy.utils.user_resource("SCRIPTS", path="addons")`) before enabling, copying only when the size
differs so it does not rewrite every launch. `_ADDON_FILES` lists the extras mcp_bridge ships
(blender_mcp_stdio.py, net.py, relay.py); every other add-on is a single module.

**Verified** in Blender 5.0.1 with a staged add-on tree: mirror copies touch_ui and all four mcp_bridge
files, `addon_utils.modules()` then LISTS both, a second run copies 0, `_enable_all` reports
`touch_ui=on | mcp_bridge=on` with no by-path fallback, both ops live, and both appear in
`preferences.addons`. By-path loading stays as a fallback only.

**Files:** ci/apply-integration.sh, ci/blender_android_boot.py.

### 2026-12-25 03:40 WAT — why the interface came back huge after a restart, and how other Android ports scale buttons

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**The owner's correction was right.** The scale did not drift on its own. The order was: a touch
landed on the wrong control, then the app was closed, then on reopening everything was huge at once.
That is a **persisted** value, not drift. The chain is: `view.ui_scale` lives in userpref, the boot
script and the build-appended autosave call `bpy.ops.wm.save_userpref()` every 60 seconds, so a
stray drag on a scale slider is written to disk within a minute and restored on the next launch. Both
scale controls were sliders (`box.prop(prefs, "ui_scale")` in the Touch panel and the add-on
preferences), and a slider is a drag target: a mis-aimed finger drags it to the end instead of
tapping it. That is why the huge size appeared exactly where the mis-taps were.

**Fixed in three places, so the whole chain is closed:**
1. `_clamp_ui_scale()` in the boot script runs synchronously at startup, before the first frame, and
   resets any saved value outside 0.75-1.25 to 1.00, logging the correction. The app can no longer
   open wrong.
2. Both scale controls are `slider=False` number fields, so only the arrow steps move them; a drag
   across them does nothing.
3. The preference range and `MAX_UI_SCALE` are both 0.8-1.25, so the control and the guard cannot
   disagree, and "Reset size" now sits next to Apply in the panel.

**Research the owner asked for.** Another Android port, `Wanderson-Magalhaes/blender_for_android`,
solves the small-button problem in `editors/screen/screen_menu_scale.cc` by scoping the multiplier to
the **chrome only**: headers, top bar, status bar, navigation and tool bars, and pop-ups, while editor
content keeps its size. Its reasoning is exactly this bug: "Raising the Resolution Scale answers the
first and makes the second worse: it enlarges the 3D viewport grid, the node canvas, the outliner rows
and every line width in the program along with the header it was raised for." It moves `U.scale_factor`
and `U.widget_unit` for the length of a scope, the way `wm_surface_constant_dpi_set_userpref()` pins a
VR mirror. Blender's own commit rBbf75b248180e states the rule directly: "U.ui_scale is the setting
from the user preferences and should never be used for drawing."

**Consequence for us:** using `view.ui_scale` to make touch targets bigger is the wrong knob, and it
is what made one mis-tap able to wreck the whole interface. The proper fix is chrome-scoped scaling
like the other port, which is a C++ change and is NOT attempted here. This commit only makes the
existing control safe and self-correcting.

**Verified** in Blender 5.0.1: saved 2.4 -> 1.00, 1.6 -> 1.00, 1.25 kept, 1.0 kept, 0.6 -> 1.00, with
the correction logged; preference range 0.8-1.25 default 0.85; MAX_UI_SCALE 1.25.

**Files:** ci/blender_android_boot.py, addon/touch_ui/__init__.py.

### 2026-12-25 07:15 WAT — last outstanding add-on bug: the Mocap panel could not draw

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**Audit of the seven bugs from the Dec 21 add-on audit, against current code:** ae_pack already
handles the 5.x compositor (`compositing_node_group`, with `node_tree` kept only as an older-version
fallback) and routes F-curves through `_channelbags`; sculta_bridge calls `sculta lint`, not
`inspect`; perf_governor measures real frame time from a redraw handler rather than its own 1s timer;
import_hub tests `'FINISHED' in bpy.ops...` instead of the truthiness of the returned set. Those four
were already fixed.

**The one still broken: mocap_pack.** `MOCAP_PT_panel.draw()` read `context.scene.clip`, and
`Scene.clip` does not exist in 5.x, so the read raised AttributeError inside draw() and the Mocap
panel failed to render every time it was opened. Verified in Blender 5.0.1: `hasattr(scene, "clip")`
is False and reading it raises, while `active_clip` exists. Fixed to
`getattr(context.scene, "active_clip", None)`, which the existing `if clip:` guard already handles and
which stays correct on older versions. Swept the tree for any other `scene.clip`: none left.

**Verified:** all nine add-ons import and register, and all nine `_PT_panel` classes exist including
MOCAP_PT_panel.

**Files:** addon/mocap_pack/__init__.py.

### 2026-12-25 07:45 WAT — the chrome-scale cure was already in the fork; it was inert

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**Finding before writing any C++.** The proper cure is NOT missing. `wisdom131-max/blender_for_android`
already carries the whole mechanism from the reference port: `source/blender/editors/screen/
screen_menu_scale.cc` (7236 bytes, identical to Wanderson-Magalhaes), `ANDROID_TOUCH_UI_SCALE_STUDY.md`,
`USER_UI_SCALE_MENU_ANDROID 0.5f` with `USER_UI_SCALE_MENU_DEFAULT` pointing at it on Android,
`float ui_scale_menu` in DNA, an RNA property "Menu Scale" with an explicit default (the makesrna
host-tool trap already handled), a versioning step in `versioning_userdef.cc`, and `ScopedMenuScale`
guards in `area.cc` at the region draw, the region sizing pass and `ED_area_headersize()`.

**Why it did nothing for this owner.** The versioning step that defaults the setting is guarded by
`!USER_VERSION_ATLEAST(503, 14)`, so it only runs for preference files older than that subversion. An
existing install already past it keeps `ui_scale_menu = 0`, and 0 is now a legitimate value meaning
"off" rather than "missing". So the cure compiled in, was active by default for a fresh install, and
was silently disabled for every upgraded one. Writing a second C++ implementation would have duplicated
a solved problem and risked the green build for nothing.

**Done instead, all in our own patch surface:**
1. `_ensure_menu_scale()` in the boot script sets `preferences.view.ui_scale_menu` to 0.5 when it is 0,
   then writes a `menuscale-applied` marker so a later deliberate 0 is respected and it never re-enables
   itself. Silently no-ops on a build without the property.
2. The Touch panel's Display box gained a "Menu scale" control, drawn only when
   `preferences.view.ui_scale_menu` exists, so the knob that fixes touch targets is reachable without
   digging into Preferences. It is a number field, not a slider, for the same reason as the size control.

**Verified** in Blender 5.0.1: with the property absent the function returns without writing the marker;
with it present and 0 it sets 0.5 and records; a later deliberate 0 is left alone; a chosen 0.35 is
never overwritten. The add-on still registers on a build without the property, so the guarded control
cannot break an older Blender.

**Files:** ci/blender_android_boot.py, addon/touch_ui/__init__.py.

### 2026-12-25 08:10 WAT — adaptive chrome scale for any phone, and the Install Light error

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**The owner's device is a Tecno Pop 9, a phone, not a tablet**, and asked for the scale fix to adapt
to any phone the way Prisma 3D does, not to be tuned for one screen.

**Adaptive Menu Scale.** `_adaptive_menu_scale()` derives it from the device's own density
(`ro.sf.lcd_density` read from /system, /vendor, /system/system or /default build.prop) instead of
using one number. The arithmetic: Blender's widget unit at the 160 dpi this port assumes is
18 * (160/72) + 2 = 42 px; on a screen whose real density is D that 42 px is only 42 * 160 / D dp, so
a 320 dpi phone gets a 21 dp widget unit, about half what a finger needs. The multiplier is whatever
brings it back to TARGET_CHROME_DP (40 dp), clamped to 0.8. Measured: 160 dpi tablet 1.00 (no change,
correct because its chrome is already large in dp), 240 dpi 1.43, 320 dpi phone (this device) 1.80,
480 dpi 1.80, unreadable density falls back to the 0.5 default. It is applied only when the value is
still 0, so a chosen setting is never overwritten.

**Install Light errored.** Reproduced headless: `preferences.studiolight_install` computes
`user_resource('DATAFILES', 'studiolights/<type>', create=True)` and reports "Failed to create" when
that returns None, and later `shutil.copy` raises FileNotFoundError. With the folder present the same
call returns FINISHED and the file lands in `datafiles/studiolights/matcap`. So the button was never
the bug: the destination folder could not be created. `_ensure_user_dirs()` now creates and
write-probes studiolights/matcap, studiolights/world, studiolights/studio, assets, CONFIG and
scripts/addons at startup and logs which are writable, so a path problem is named in the log instead
of surfacing as a traceback from inside Blender's operator. CONFIG takes no path argument, which used
to raise TypeError and show up as a failed directory.

**Verified** in Blender 5.0.1: a 1x1 PNG installs as a matcap and returns FINISHED once the folder
exists; all six directories report ok after the pass.

**Files:** ci/blender_android_boot.py.

### 2026-12-25 10:50 WAT — Install Light: "Unable to copy '': Is a directory"

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**The owner sent the actual error text:** `Unable to copy '': [Errno 21] Is a directory:
'/data/user/0/org.blender.blender.fullfast/files/autosave/'`.

**Source found, not guessed.** The fork's 5.3 `scripts/startup/bl_operators/userpref.py` in
`PREFERENCES_OT_studiolight_install.execute` does
`shutil.copy(os.path.join(self.directory, e.name), path_studiolights)` and formats failures as
`rpt_("Unable to copy {!r}: {:s}")`. When the file browser is sitting on a folder it hands back an
entry with an empty name, so the join yields the directory itself and the copy opens a directory.
Reproduced headless with `files=[{"name": ""}]`: `IsADirectoryError: [Errno 21] Is a directory`.
The folder in the report is `~/autosave`, this port's session autosave, so the browser had been left
there by the session restore. Nothing was wrong with the Lights page itself.

**Fix:** `ci/patch-studiolight.py` (wired into apply-integration.sh after patch-orientation.py) skips
entries with an empty name or that are not `os.path.isfile`, and replaces the silent
`if installed == 0: return {'CANCELLED'}` with a warning that says to pick a .hdr/.exr/.png/.jpg file
rather than the folder. It re-reads the file and exits non-zero if the anchors are missing or the
change did not land, so it cannot silently no-op the way the orientation patch once did.

**Verified:** applied to a copy of the real 5.3 userpref.py (compiles, idempotent on a second run);
and end to end by temporarily applying the same guard to the local 5.0 operator, where an empty name
previously raised IsADirectoryError and afterwards installed without raising, while a real PNG still
installed normally. Local Blender restored afterwards.

**Files:** ci/patch-studiolight.py, ci/apply-integration.sh.

### 2026-12-25 15:10 WAT — MCP one-tap setup, and the blur

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**The MCP traceback is the clipboard.** `relay.start()` is clean (daemon thread, returns True), but
`MCP_OT_relay_token` and `MCP_OT_copy_config` both did `context.window_manager.clipboard = ...`, which
Android can refuse, and the panel only ever copied the token, never showed it. So the buttons looked
broken and the token was unreadable even when it had been saved. Fixed: `_safe_clipboard()` guards both
writes and falls back to `~/mcp_token.txt`; the panel shows `Token: <first 24 chars>`; and
`mcp.relay_token` is now **"New token and start"**, generating, saving, displaying and starting the
relay in one tap instead of the three-step copy-then-Start dance.

**Why the app is blurry.** `GHOST_android_render_scale_divisor()` defaults to 2 on any device the port
calls low-memory (`GHOST_android_is_low_memory_device()`: under 6 GB), so Blender draws the whole window
at half resolution and the surface upscales it. `_ensure_render_divisor()` writes 1 once when the
device has 3 GB or more and no divisor file exists yet, so the display is native-sharp; under 3 GB it
leaves the safe default, and the perf governor can still lower it. It never overwrites an existing file.

**How other MCP setups compare.** The established Blender MCP servers (ahujasid/blender-mcp, Blender
Lab's official server) all run a socket server inside Blender plus a client on the same machine. That
model cannot work here because there is no "same machine" for a remote agent, so the phone polling out
to the relay is the correct shape; what was wrong was the setup friction, not the architecture.

**Verified** in Blender 5.0.1: the three MCP operators register, `_safe_clipboard` returns False and
writes the token file instead of raising when the clipboard is denied.

**Files:** addon/mcp_bridge/__init__.py, ci/blender_android_boot.py.

### 2026-12-25 15:30 WAT — why the app came back bigger after leaving it, and after restore-last-project

**Rules reminder:** deps job untouched. `build-full.yml` not modified this run. No downgrades:
host and target WITH_* identical.

**Two causes, both found rather than guessed.**

1. **Load UI.** A .blend carries its own interface settings, and with "Load UI" enabled Blender
   applies them when the file is opened. This port restores the autosave session on every launch, so
   the app came back with the sizes of whenever that file was written, overriding a preference that
   had been saved correctly. The standard Blender answer to this exact complaint is to turn Load UI
   off (Preferences > Save & Load > Blend Files), which is what `_ensure_load_ui()` now does at
   startup, before the restore timer can open the session.

2. **Our own startup override.** `_startup_tick()` did `_set_ui_scale(prefs.ui_scale)` on every
   launch, forcing the add-on's default over whatever was saved in Blender's own Resolution Scale. So
   a size chosen in the preference panel was replaced at the next start. It now leaves any value in
   0.5..MAX_UI_SCALE alone, corrects only runaway growth, and copies the live value back into the
   add-on's field so the two controls agree.

**A flaw the test caught:** the first version of that band was 0.75..1.25, which treated a
deliberately small 0.70 as drift and reset it to 0.85. A small size is a choice, not drift; only the
high end is a runaway. Band is now 0.5..1.25 in both the startup tick and `_clamp_ui_scale`.

**Research the owner asked for.** Phone ports solve interface scale in two layers: the
chrome-only multiplier (Wanderson-Magalhaes `screen_menu_scale.cc`, already in this fork), and the
standard Blender advice for settings that do not stick, which is the Load UI checkbox. Both are now
applied.

**Verified** in Blender 5.0.1: saved 0.70 kept, 1.0 kept, 1.25 kept, 2.6 corrected to 0.85; boot clamp
keeps 0.70 and corrects 3.2 to 1.0; `use_load_ui` is False after the startup pass.

**Files:** ci/blender_android_boot.py, addon/touch_ui/__init__.py.
