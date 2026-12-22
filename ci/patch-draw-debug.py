#!/usr/bin/env python3
"""Guard the draw-debug storage buffer so startup cannot dereference null.

The TECNO KL4 crash from the phone's bug report is:

    #00 GPU_storagebuf_update(StorageBuf*, void const*)+0    <- null deref
    #01 draw::DebugDraw::reset()+336
    #02 GPU_context_create(GHOST_IWindow*, GHOST_IContext*)+500
    #04 wm_window_ghostwindows_ensure(wmWindowManager*)
    #06 wm_homefile_read_ex(...)   #07 WM_init(...)

`DebugDraw::reset()` runs a second time from `GPU_context_create()`, before the GPU
backend has allocated the storage buffer. `StorageBuffer::push_update()` forwards a
null `gpu::StorageBuf *` to `GPU_storagebuf_update()`, which writes through it and
faults on address 0. Every startup that reached this point died with SIGSEGV, which
is the "small crashing" seen on the device.

The guard only skips the upload when there is no buffer yet. The CPU side still
resets, so the first frame after the context exists behaves exactly as before.
"""
import pathlib
import sys

SRC = pathlib.Path(sys.argv[1])
TARGET = SRC / "source/blender/draw/intern/draw_debug.cc"

OLD = "    gpu_draw_buf_.current()->push_update();\n"

NEW = """    /* Android: reset() also runs from GPU_context_create(), before the GPU backend
     * can allocate the storage buffer. StorageBuffer::push_update() passes the
     * underlying gpu::StorageBuf to GPU_storagebuf_update() without a null check,
     * so an early reset dereferences address 0 and kills startup. Skip the upload
     * until there is a buffer to upload to; the CPU reset above still happened. */
    if (DebugDrawBuf *gpu_buf = gpu_draw_buf_.current();
        gpu_buf != nullptr && *gpu_buf != nullptr)
    {
      gpu_buf->push_update();
    }
"""


def main() -> int:
    if not TARGET.exists():
        print("  draw-debug patch: target missing, skipped")
        return 0
    text = TARGET.read_text(encoding="utf-8")

    if "Android: reset() also runs from GPU_context_create()" in text:
        print("  draw-debug patch: already applied")
        return 0
    if text.count(OLD) != 1:
        print(f"  draw-debug patch: anchor found {text.count(OLD)} times, skipped")
        return 0

    TARGET.write_text(text.replace(OLD, NEW, 1), encoding="utf-8")
    print("  draw-debug patch: null storage buffer guarded in DebugDraw::reset()")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
