"""Screenshot both signup variants straight from demo-app/server.mjs's page() (no Flagsmith call).

Extracts FORMS + page() from server.mjs, renders each variant to HTML with node, and screenshots
it with Playwright into video/assets/app_six.png and app_three.png.

    python video/capture_app.py [--chrome /path/to/chrome]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "demo-app" / "server.mjs"
ASSETS = ROOT / "video" / "assets"


def block(src: str, start: str) -> str:
    """Return the balanced {...}/[...] block that begins at `start`."""
    i = src.index(start)
    j = min(k for k in (src.find("{", i), src.find("[", i)) if k != -1)
    open_c = src[j]
    close_c = "}" if open_c == "{" else "]"
    depth = 0
    for k in range(j, len(src)):
        depth += src[k] == open_c
        depth -= src[k] == close_c
        if depth == 0:
            return src[i:k + 1]
    raise ValueError(f"unbalanced block at {start}")


def render_html() -> dict[str, str]:
    page_mod = ROOT / "demo-app" / "page.mjs"
    if page_mod.exists():  # the page markup lives in its own module
        js = (f"import {{ page }} from {json.dumps(page_mod.as_uri())};"
              'process.stdout.write(JSON.stringify({control: page("control"), three_field: page("three_field")}));')
        out = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True, check=True)
        return json.loads(out.stdout)
    src = SERVER.read_text("utf-8")
    forms = block(src, "const FORMS")
    page = block(src, "function page(")
    helpers = "".join(block(src, f"function {m}(") for m in re.findall(r"function (esc\w*|escape\w*)\(", src))
    js = f"""{forms};\n{helpers}\n{page}\nprocess.stdout.write(JSON.stringify({{
      control: page("control"), three_field: page("three_field") }}));"""
    out = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


async def shoot(pages: dict[str, str], chrome: str | None) -> None:
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = await b.new_page(viewport={"width": 1280, "height": 800}, device_scale_factor=2)
        for variant, name in (("control", "app_six.png"), ("three_field", "app_three.png")):
            await pg.set_content(pages[variant], wait_until="networkidle")
            await pg.wait_for_timeout(1500)
            await pg.screenshot(path=str(ASSETS / name), full_page=True)
            print("wrote", name)
        await b.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome")
    a = ap.parse_args()
    asyncio.run(shoot(render_html(), a.chrome))
