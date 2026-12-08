"""Uploads a hand-made video (not made by the bot) to YouTube and Instagram.

The folder must hold short.mp4, script.json (title, description, tags) and optionally thumb.png.
script.json "youtube_only": true skips Instagram (used for the weekly 16:9 longer video).

    python -m bot.custom custom/lion-story
"""
import json
import pathlib
import sys

from . import instagram, youtube_upload


def run(folder):
    folder = pathlib.Path(folder)
    video = folder / "short.mp4"
    script = json.loads((folder / "script.json").read_text(encoding="utf-8"))
    thumb = folder / "thumb.png"
    print(f"Uploading: {script['title']}")
    result = {}

    if youtube_upload.configured():
        video_id = youtube_upload.upload(video, thumb if thumb.exists() else video, script, privacy="public")
        result["youtube"] = f"https://youtu.be/{video_id}"
        print(f"YouTube: {result['youtube']}")
    else:
        print("YouTube secrets missing - skipped")

    if script.get("youtube_only"):
        print("Instagram skipped (youtube_only)")
    elif instagram.configured():
        result["instagram"] = str(instagram.publish(video, script))
        print(f"Instagram: {result['instagram']}")
    else:
        print("Instagram secrets missing - skipped")
    return result


def main():
    run(sys.argv[1])


if __name__ == "__main__":
    main()
