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
