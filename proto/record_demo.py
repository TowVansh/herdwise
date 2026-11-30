"""Walks through the demo in headless Edge: a screenshot of every tab (out/shots/) and a video (out/demo.mp4).

Usage: py record_demo.py [--no-video]
"""
import os
import shutil
import subprocess
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
PORT = 8766
FFMPEG = shutil.which("ffmpeg") or r"C:\Users\Towering\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-8.1.2-full_build\bin\ffmpeg.exe"


def wait_ready(page):
    page.wait_for_selector("[data-testid='stMetric']", timeout=120_000)
    for _ in range(120):  # until Streamlit stops running the script
        if not page.query_selector("[data-testid='stStatusWidget'] *"):
            break
        time.sleep(0.5)
    time.sleep(1.5)


def slide(page, label, presses):
    thumb = page.get_by_role("slider", name=label)
    thumb.focus()
    for _ in range(presses):
        page.keyboard.press("ArrowRight")
        time.sleep(0.03)
    wait_ready(page)


def choose(page, label, option):
    box =page.locator("[data-testid='stSelectbox']").filter(has_text=label).first
    box.click()
    page.get_by_role("option", name=option, exact=True).click()
    wait_ready(page)


def main():
    video = "--no-video" not in sys.argv
    shots = os.path.join(OUT, "shots")
    os.makedirs(shots, exist_ok=True)
    vid_dir = os.path.join(OUT, "video_tmp")
    server = subprocess.Popen([sys.executable, "-m", "streamlit", "run", "app.py", "--server.headless", "true",
                               "--server.port", str(PORT), "--browser.gatherUsageStats", "false",
                               "--theme.base", "light"], cwd=HERE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://localhost:{PORT}/_stcore/health", timeout=2)
                break
            except OSError:
                time.sleep(1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            # --no-video: a tall window, so each screenshot shows the whole tab
            ctx = browser.new_context(viewport={"width": 1440, "height": 900 if video else 2600},
                                      record_video_dir=vid_dir if video else None,
                                      record_video_size={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.goto(f"http://localhost:{PORT}")
            wait_ready(page)
            pause = 3.0 if video else 1.0  # the video needs time to read each screen
            page.mouse.move(820, 500)
            time.sleep(pause)
            page.screenshot(path=os.path.join(shots, "1_card.png"), full_page=True)
            page.mouse.wheel(0, 450)
            time.sleep(pause)
            page.mouse.wheel(0, -450)
            choose(page, "Underlying", "ETH")
            slide(page, "Subscribers", 40)
            time.sleep(pause)
            page.screenshot(path=os.path.join(shots, "1_card_bigger_crowd.png"), full_page=True)
            if video:
                page.get_by_role("slider", name="Subscribers").press("End")  # 1,000 subscribers: watch the cost climb
                wait_ready(page)
                page.mouse.move(820, 500)
                page.mouse.wheel(0, 450)
                time.sleep(2 * pause)
                page.mouse.wheel(0, -450)
            for i, name in enumerate(["2 Hidden herd", "3 Crowd forecast", "4 Herd Route", "5 Stress exit",
                                      "6 Calibration", "Evidence", "Live now"], start=2):
                page.get_by_role("tab", name=name).click()
                page.mouse.move(820, 500)
                time.sleep(2 * pause)
                page.mouse.wheel(0, 500)
                time.sleep(1.5 * pause)
                if video and name.endswith("Hidden herd"):
                    page.mouse.wheel(0, 900)  # the real-tape herds below the simulated test
                    time.sleep(2 * pause)
                    page.mouse.wheel(0, -900)
                if video and name == "Live now":
                    page.get_by_role("button", name="Run now (about 25 s)").click()
                    time.sleep(32)
                    page.mouse.wheel(0, 700)
                    time.sleep(2 * pause)
                    page.mouse.wheel(0, -700)
                page.mouse.wheel(0, -500)
                page.screenshot(path=os.path.join(shots, f"{i}_{name.split(' ', 1)[-1].replace(' ', '_').lower()}.png"),
                                full_page=True)
            ctx.close()
            browser.close()
        if video:
            webm = [os.path.join(vid_dir, f) for f in os.listdir(vid_dir) if f.endswith(".webm")][0]
            subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", webm, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-crf", "26", "-movflags", "+faststart", os.path.join(OUT, "demo.mp4")], check=True)
            shutil.rmtree(vid_dir, ignore_errors=True)
    finally:
        server.terminate()
    print("shots:", sorted(os.listdir(shots)))


if __name__ == "__main__":
    main()
