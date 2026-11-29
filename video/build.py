"""Render the demo video: HTML scenes + narration -> video/verdict-demo.mp4.

Each scene is rendered frame by frame under a controlled clock, so motion is perfectly smooth
on any machine. Playwright's fake timers drive setTimeout/rAF/Date, and every CSS/Web Animation
is paused and seeked to the frame time. Frames are piped straight into ffmpeg.

    python video/build.py --voice-dir <dir with NN_name.wav> [--fps 25] [--only 03_app]
Requires: playwright (+ a Chrome), ffmpeg.
"""
from __future__ import annotations

import argparse
import asyncio
import functools
import http.server
import json
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "video"
W, H = 1920, 1080


def serve(port: int) -> http.server.ThreadingHTTPServer:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args: object) -> None:  # keep render output readable
            pass

    handler = functools.partial(Quiet, directory=str(ROOT))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


SEEK_JS = """(t) => { for (const a of document.getAnimations()) { a.pause(); a.currentTime = t; } }"""


async def render_scene(browser, port: int, scene: dict, fps: int, out: Path, chrome_errors: list) -> None:
    ctx = await browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=1)
    page = await ctx.new_page()
    page.on("console", lambda m: chrome_errors.append(f"{scene['id']}: {m.text}")
            if m.type == "error" and "favicon" not in (m.location or {}).get("url", "") else None)
    page.on("pageerror", lambda e: chrome_errors.append(f"{scene['id']}: {e}"))
    await page.clock.install(time=0)
    await page.clock.pause_at(1)  # frozen until we advance it, one frame at a time
    await page.goto(f"http://127.0.0.1:{port}/video/scenes/{scene['id']}.html", wait_until="load")
    await page.wait_for_load_state("networkidle")
    await page.evaluate("document.fonts.ready")
    frames = round(scene["scene"] * fps)
    if 1000 % fps:
        raise ValueError("fps must divide 1000 (e.g. 25, 40, 50) so the fake clock stays exact")
    step_ms = 1000 // fps
    ff = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-framerate", str(fps), "-c:v", "mjpeg",
         "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
         "-r", str(fps), str(out)], stdin=subprocess.PIPE)
    assert ff.stdin is not None
    for i in range(frames):
        if i:
            await page.clock.run_for(step_ms)
        await page.evaluate(SEEK_JS, i * step_ms)
        ff.stdin.write(await page.screenshot(type="jpeg", quality=93))
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on {scene['id']}")
    await ctx.close()


def mux(voice_dir: Path, timings: list[dict], clips: list[Path], out: Path) -> None:
    """Concat scene clips; lay each narration at its scene start + lead; loudness-normalise."""
    lst = VIDEO / ".build" / "clips.txt"
    lst.write_text("".join(f"file '{c.as_posix()}'\n" for c in clips))
    silent = VIDEO / ".build" / "silent.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", str(silent)], check=True)
    inputs, filters, t = [], [], 0.0
    for i, s in enumerate(timings):
        inputs += ["-i", str(voice_dir / f"{s['id']}.wav")]
        delay = int((t + s["lead"]) * 1000)
        filters.append(f"[{i + 1}:a]aresample=48000,adelay={delay}|{delay}[a{i}]")
        t += s["scene"]
    mix = "".join(f"[a{i}]" for i in range(len(timings)))
    filters.append(f"{mix}amix=inputs={len(timings)}:normalize=0,"
                   "highpass=f=70,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=200,"
                   "loudnorm=I=-16:TP=-2:LRA=9,alimiter=limit=0.79:level=disabled,apad[aout]")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(silent), *inputs,
                    "-filter_complex", ";".join(filters), "-map", "0:v", "-map", "[aout]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                    "-movflags", "+faststart", "-t", f"{t:.3f}", str(out)], check=True)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice-dir", type=Path, required=True)
    ap.add_argument("--fps", type=int, default=25)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--chrome", default=None, help="path to a Chrome/Chromium binary")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    from playwright.async_api import async_playwright

    timings = json.loads((VIDEO / "timings.json").read_text())
    build = VIDEO / ".build"
    build.mkdir(exist_ok=True)
    srv = serve(8765)
    errors: list[str] = []
    todo = [s for s in timings if not a.only or s["id"] in a.only]
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=a.chrome, args=["--no-sandbox", "--hide-scrollbars"])
        sem = asyncio.Semaphore(a.workers)

        async def one(s: dict) -> None:
            async with sem:
                await render_scene(browser, 8765, s, a.fps, build / f"{s['id']}.mp4", errors)
                print(f"rendered {s['id']} ({s['scene']}s)", flush=True)

        await asyncio.gather(*(one(s) for s in todo))
        await browser.close()
    srv.shutdown()
    if errors:
        print("console errors:\n  " + "\n  ".join(errors[:20]))
    if not a.only:
        out = VIDEO / "verdict-demo.mp4"
        mux(a.voice_dir, timings, [build / f"{s['id']}.mp4" for s in timings], out)
        print(f"wrote {out}")


if __name__ == "__main__":
    asyncio.run(main())
