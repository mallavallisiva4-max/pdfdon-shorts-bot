"""Nightly pdfdon video at 11:11 PM India time.

The laptop task (pipeline/nightly.py, ~23:05 IST) pushes the next approved episode to custom/<name>/ and then
writes state/nightly_tick.json {"folder": "custom/<name>", ...}. That push starts the "Nightly Video" workflow,
which runs this: wait until 23:11 IST, upload to YouTube (+ Instagram unless youtube_only), and record it in
state/nightly_done.json so the same folder is never posted twice.

    python -m bot.nightly            # reads state/nightly_tick.json
    python -m bot.nightly --no-wait  # upload now
"""
import datetime as dt
import json
import pathlib
import sys
import time

from . import custom

ROOT = pathlib.Path(__file__).resolve().parent.parent
TICK = ROOT / "state" / "nightly_tick.json"
DONE = ROOT / "state" / "nightly_done.json"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def main():
    tick = json.loads(TICK.read_text(encoding="utf-8"))
    if tick.get("check_instagram"):   # test only: is the Instagram token still accepted? posts nothing
        import os
        from . import instagram
        tok = os.environ.get("IG_ACCESS_TOKEN", "")
        print("Instagram token type:", "Instagram Login" if tok.startswith("IG") else "Facebook Page", "| configured:", instagram.configured())
        r = instagram._call(tok, "GET", os.environ["IG_USER_ID"], fields="username,media_count")
        print("Instagram OK:", r.get("username"), "media", r.get("media_count"))
        return
    folder = tick["folder"]
    done = json.loads(DONE.read_text(encoding="utf-8")) if DONE.exists() else []
    if any(d["folder"] == folder for d in done):
        print(f"{folder} was already posted - nothing to do.")
        return
    if not (ROOT / folder / "short.mp4").exists():
        sys.exit(f"{folder}/short.mp4 is missing")

    now = dt.datetime.now(IST)
    target = now.replace(hour=23, minute=11, second=0, microsecond=0)
    if "--no-wait" not in sys.argv and now.hour >= 22 and now < target:
        wait = (target - now).total_seconds()
        print(f"Waiting {wait / 60:.1f} min until 23:11 IST ...", flush=True)
        time.sleep(wait)

    error = None
    try:
        result = custom.run(ROOT / folder)
    except Exception as e:   # recorded anyway, so a re-run never posts the same video twice on YouTube
        result, error = {"error": repr(e)[:300]}, e
    done.append({"folder": folder, "at": dt.datetime.now(IST).isoformat(timespec="minutes"), **result})
    DONE.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    print("recorded in state/nightly_done.json")
    if error:
        raise error


if __name__ == "__main__":
    main()
