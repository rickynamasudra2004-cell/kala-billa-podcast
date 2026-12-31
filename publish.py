#!/usr/bin/env python3
"""
Podcast Publisher for Spotify for Creators (via RSS 2.0 + iTunes namespace).

Adds a new audio episode (e.g. exported from NotebookLM) to episodes/,
updates episodes.json, and regenerates rss.xml so Spotify for Creators
automatically pulls and publishes new episodes.
"""

import argparse
import datetime
import email.utils
import json
import os
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
MANIFEST_PATH = BASE_DIR / "episodes.json"
RSS_PATH = BASE_DIR / "rss.xml"
EPISODES_DIR = BASE_DIR / "episodes"

ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ATOM_NS = "http://www.w3.org/2005/Atom"
ET.register_namespace("itunes", ITUNES_NS)
ET.register_namespace("atom", ATOM_NS)


def load_config() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_episodes() -> list:
    if not MANIFEST_PATH.exists():
        return []
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_episodes(episodes: list) -> None:
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(episodes, f, indent=2, ensure_ascii=False)


def convert_to_mp3(src: Path, dst: Path) -> None:
    if src.suffix.lower() == ".mp3":
        shutil.copy2(src, dst)
        return
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            f"ffmpeg is required to convert {src.suffix} to .mp3. Install with: sudo apt-get install -y ffmpeg"
        )
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(src), "-codec:a", "libmp3lame", "-b:a", "128k", str(dst)],
        check=True,
    )


def get_audio_duration(path: Path) -> str:
    if shutil.which("ffprobe") is None:
        return "00:00:00"
    try:
        out = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            text=True,
        ).strip()
        total = int(float(out))
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"
    except Exception:
        return "00:00:00"


def generate_rss(config: dict, episodes: list) -> None:
    base_url = config["base_url"].rstrip("/")
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = config["title"]
    ET.SubElement(channel, "description").text = config["description"]
    ET.SubElement(channel, "link").text = config.get("site_url", base_url)
    ET.SubElement(channel, "language").text = config.get("language", "en")
    ET.SubElement(
        channel,
        f"{{{ATOM_NS}}}link",
        {"href": f"{base_url}/rss.xml", "rel": "self", "type": "application/rss+xml"},
    )
    ET.SubElement(channel, f"{{{ITUNES_NS}}}author").text = config.get("author", "")
    ET.SubElement(channel, f"{{{ITUNES_NS}}}explicit").text = str(config.get("explicit", "false")).lower()
    ET.SubElement(channel, f"{{{ITUNES_NS}}}category", {"text": config.get("category", "Technology")})

    owner = ET.SubElement(channel, f"{{{ITUNES_NS}}}owner")
    ET.SubElement(owner, f"{{{ITUNES_NS}}}name").text = config.get("author", "")
    ET.SubElement(owner, f"{{{ITUNES_NS}}}email").text = config.get("email", "")

    if config.get("cover_image"):
        ET.SubElement(channel, f"{{{ITUNES_NS}}}image", {"href": config["cover_image"]})

    for ep in reversed(episodes):
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = ep["title"]
        ET.SubElement(item, "description").text = ep["description"]
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = ep["guid"]
        ET.SubElement(item, "pubDate").text = ep["pub_date"]
        ET.SubElement(
            item,
            "enclosure",
            {
                "url": f"{base_url}/episodes/{ep['filename']}",
                "length": str(ep["size_bytes"]),
                "type": "audio/mpeg",
            },
        )
        ET.SubElement(item, f"{{{ITUNES_NS}}}duration").text = ep.get("duration", "00:00:00")
        ET.SubElement(item, f"{{{ITUNES_NS}}}summary").text = ep["description"]

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ")
    tree.write(RSS_PATH, encoding="utf-8", xml_declaration=True)


def add_episode(audio_file: str, title: str, description: str, duration: str | None = None) -> dict:
    src = Path(audio_file).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")

    EPISODES_DIR.mkdir(parents=True, exist_ok=True)
    config = load_config()
    episodes = load_episodes()

    slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in title.lower()).strip("-")[:60]
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    filename = f"{timestamp}-{slug or 'episode'}.mp3"
    dst = EPISODES_DIR / filename

    convert_to_mp3(src, dst)
    size_bytes = dst.stat().st_size
    ep_duration = duration or get_audio_duration(dst)
    pub_date = email.utils.format_datetime(datetime.datetime.now(datetime.timezone.utc))

    ep = {
        "guid": str(uuid.uuid4()),
        "title": title,
        "description": description,
        "filename": filename,
        "size_bytes": size_bytes,
        "duration": ep_duration,
        "pub_date": pub_date,
    }
    episodes.append(ep)
    save_episodes(episodes)
    generate_rss(config, episodes)
    return ep


def main() -> int:
    parser = argparse.ArgumentParser(description="Add an episode and regenerate Spotify-ready rss.xml")
    parser.add_argument("--audio", required=True, help="Path to input audio file (.mp3, .wav, .m4a)")
    parser.add_argument("--title", required=True, help="Episode title")
    parser.add_argument("--description", required=True, help="Episode description / show notes")
    parser.add_argument("--duration", default=None, help="Optional duration HH:MM:SS")
    args = parser.parse_args()

    ep = add_episode(args.audio, args.title, args.description, args.duration)
    print(f"Published to RSS: {ep['title']} -> {RSS_PATH}")
    print(f"Audio file: {EPISODES_DIR / ep['filename']} ({ep['size_bytes']} bytes, {ep['duration']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
