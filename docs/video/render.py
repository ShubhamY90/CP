import asyncio, subprocess
from playwright.async_api import async_playwright
FPS=30
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(channel="chrome", args=["--no-sandbox"])
        pg = await b.new_page(viewport={"width":1920,"height":1080})
        await pg.goto("file:///root/video/film_built.html"); await pg.wait_for_timeout(800)
        total = await pg.evaluate("TOTAL")
        ff = subprocess.Popen(["ffmpeg","-y","-loglevel","error","-f","image2pipe","-framerate",str(FPS),"-c:v","mjpeg","-i","-",
            "-c:v","libx264","-preset","slow","-crf","18","-pix_fmt","yuv420p","-movflags","+faststart","-an","/root/video/claimpilot-film.mp4"],stdin=subprocess.PIPE)
        n=int(total*FPS)
        for i in range(n):
            await pg.evaluate(f"setTime({i/FPS})")
            ff.stdin.write(await pg.screenshot(type="jpeg", quality=92))
        ff.stdin.close(); ff.wait(); await b.close(); print("frames", n)
asyncio.run(main())
