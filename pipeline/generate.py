#!/usr/bin/env python3
"""AI Nieuws — zet een geschreven nieuwsscript om in een podcastaflevering.

Stappen:
  1. Tekst naar spraak via ElevenLabs (model eleven_v4).
  2. MP3 opslaan in episodes/<datum>.mp3.
  3. episodes.json (voor de apps) en feed.xml (RSS) bijwerken.
  4. Committen en pushen (doet de workflow, of dit script zonder --no-push).

Draait via GitHub Actions (.github/workflows/podcast.yml) zodra er een
incoming/<datum>.json in de repo verschijnt. Lokaal kan het ook, vanuit de repo-root:
  ELEVENLABS_API_KEY=... python3 pipeline/generate.py --episode incoming/<datum>.json --no-push

Staat de podcast op pauze (status.json, ingesteld vanuit de app), dan stopt het
script zonder iets te maken, tenzij --force wordt meegegeven.

episode.json bevat: {"title", "summary", "headlines": [...], "script"}.
Configuratie via omgevingsvariabelen (in Actions: repo-secret ELEVENLABS_API_KEY),
of lokaal in ~/.config/ai-nieuws/config.env.
"""

import argparse
import datetime as dt
import email.utils
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

from status import pause_reason

ROOT = Path(__file__).resolve().parent.parent
FEED_DIR = ROOT  # de repo-root is de site (GitHub Pages)
EPISODES_DIR = FEED_DIR / "episodes"
CONFIG_PATH = Path.home() / ".config" / "ai-nieuws" / "config.env"

MODEL_ID = "eleven_v4"
OUTPUT_FORMAT = "mp3_44100_128"
BITRATE = 128_000
MAX_CHARS = 9_000  # eleven_v4 accepteert tot 10.000 tekens per request
# 0 = niets automatisch weggooien; opruimen gaat via de verwijderknop in de app.
KEEP_EPISODES = int(os.environ.get("KEEP_EPISODES", "0"))

# De python.org-installatie heeft geen eigen CA-bundel; gebruik die van macOS.
SSL_CONTEXT = ssl.create_default_context(
    cafile="/etc/ssl/cert.pem" if Path("/etc/ssl/cert.pem").exists() else None)

PODCAST = {
    "title": "AI Nieuws",
    "subtitle": "Elke week in tien minuten bij",
    "description": "Elke maandag om acht uur het belangrijkste AI-nieuws van de afgelopen week, "
                   "zakelijk en to the point.",
    "author": "AI Nieuws",
    "language": "nl",
}


def load_config() -> dict:
    cfg = {}
    if CONFIG_PATH.exists():
        for line in CONFIG_PATH.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip('"').strip("'")
    cfg.update({k: v for k, v in os.environ.items() if k.startswith(("ELEVENLABS_", "FEED_")) and v})
    if not cfg.get("ELEVENLABS_API_KEY"):
        sys.exit("ELEVENLABS_API_KEY ontbreekt (repo-secret of config.env)")
    cfg.setdefault("ELEVENLABS_VOICE_ID", "onwK4e9ZLuTAKqWW03F9")  # 'Daniel', nieuwslezer
    cfg.setdefault("FEED_BASE_URL", "https://rappar64.github.io/ai-nieuws-podcast")
    return cfg


def chunk_text(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Splits op alinea's zodat iedere request onder de tekenlimiet blijft."""
    chunks, current = [], ""
    for para in [p.strip() for p in text.split("\n\n") if p.strip()]:
        if current and len(current) + len(para) + 2 > limit:
            chunks.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        chunks.append(current)
    return chunks


def tts_request(cfg: dict, payload: dict) -> bytes:
    url = (f"https://api.elevenlabs.io/v1/text-to-speech/{cfg['ELEVENLABS_VOICE_ID']}"
           f"?output_format={OUTPUT_FORMAT}")
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={
            "xi-api-key": cfg["ELEVENLABS_API_KEY"],
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300, context=SSL_CONTEXT) as resp:
        return resp.read()


def synthesize(cfg: dict, text: str) -> bytes:
    chunks = chunk_text(text)
    audio = b""
    for i, chunk in enumerate(chunks):
        payload = {
            "text": chunk,
            "model_id": MODEL_ID,
            "language_code": "nl",
            # Rustige, stabiele zakelijke voordracht: hoge stabiliteit, geen overdreven stijl.
            "voice_settings": {
                "stability": 0.65,
                "similarity_boost": 0.8,
                "style": 0.1,
                "use_speaker_boost": True,
                "speed": 1.0,
            },
        }
        if i > 0:
            payload["previous_text"] = chunks[i - 1][-1000:]
        if i < len(chunks) - 1:
            payload["next_text"] = chunks[i + 1][:1000]

        for attempt in range(3):
            try:
                audio += tts_request(cfg, payload)
                break
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors="replace")[:500]
                if e.code in (400, 422) and "voice_settings" in payload:
                    # Sommige modellen accepteren niet alle instellingen; probeer zonder.
                    print(f"ElevenLabs {e.code}: {body} — opnieuw zonder voice_settings", file=sys.stderr)
                    payload.pop("voice_settings")
                    payload.pop("language_code", None)
                    continue
                if e.code in (429, 500, 502, 503) and attempt < 2:
                    time.sleep(10 * (attempt + 1))
                    continue
                sys.exit(f"ElevenLabs-fout {e.code}: {body}")
        else:
            sys.exit("ElevenLabs: aanvraag mislukt na meerdere pogingen")
    return audio


def load_index() -> dict:
    path = FEED_DIR / "episodes.json"
    if path.exists():
        return json.loads(path.read_text())
    return {"podcast": PODCAST, "episodes": []}


def write_rss(index: dict, base_url: str) -> None:
    items = []
    for ep in index["episodes"]:
        pub = email.utils.format_datetime(dt.datetime.fromisoformat(ep["publishedAt"]))
        items.append(f"""    <item>
      <title>{escape(ep['title'])}</title>
      <description>{escape(ep['summary'])}</description>
      <guid isPermaLink="false">{ep['id']}</guid>
      <pubDate>{pub}</pubDate>
      <enclosure url="{escape(ep['audioURL'])}" length="{ep['sizeBytes']}" type="audio/mpeg"/>
      <itunes:duration>{int(ep['duration'])}</itunes:duration>
    </item>""")
    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <title>{escape(PODCAST['title'])}</title>
    <link>{base_url}</link>
    <language>{PODCAST['language']}</language>
    <description>{escape(PODCAST['description'])}</description>
    <itunes:author>{escape(PODCAST['author'])}</itunes:author>
    <itunes:image href="{base_url}/cover.png"/>
    <itunes:category text="Technology"/>
{chr(10).join(items)}
  </channel>
</rss>
"""
    (FEED_DIR / "feed.xml").write_text(rss)


def git(*args: str) -> None:
    subprocess.run(["git", "-C", str(FEED_DIR), *args], check=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True, help="JSON met title, summary, headlines, script")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--replace", action="store_true", help="bestaande aflevering van die datum overschrijven")
    ap.add_argument("--force", action="store_true", help="ook maken als de podcast op pauze staat")
    ap.add_argument("--kind", default="weekly", choices=["weekly", "daily"])
    args = ap.parse_args()

    if not args.no_push:
        git("pull", "--rebase", "--quiet")  # haalt ook een pauze op die vanuit de app is gezet
    reason = pause_reason(dt.date.fromisoformat(args.date))
    if reason and not args.force:
        print(f"Niets gemaakt: de podcast is {reason} (zie status.json).")
        sys.exit(3)

    cfg = load_config()
    ep_in = json.loads(Path(args.episode).read_text())
    for key in ("title", "summary", "headlines", "script"):
        if not ep_in.get(key):
            sys.exit(f"episode.json mist '{key}'")

    index = load_index()
    if any(e["id"] == args.date for e in index["episodes"]) and not args.replace:
        sys.exit(f"Aflevering {args.date} bestaat al (gebruik --replace)")

    print(f"Spraak genereren ({len(ep_in['script'])} tekens, model {MODEL_ID})…")
    audio = synthesize(cfg, ep_in["script"])
    EPISODES_DIR.mkdir(parents=True, exist_ok=True)
    mp3 = EPISODES_DIR / f"{args.date}.mp3"
    mp3.write_bytes(audio)
    duration = round(len(audio) * 8 / BITRATE, 1)
    print(f"Opgeslagen: {mp3} ({len(audio) / 1e6:.1f} MB, {duration / 60:.1f} min)")

    now = dt.datetime.now().astimezone()
    published = dt.datetime.combine(dt.date.fromisoformat(args.date), now.timetz()).isoformat(timespec="seconds")
    base = cfg["FEED_BASE_URL"].rstrip("/")
    episode = {
        "id": args.date,
        "kind": args.kind,
        "title": ep_in["title"],
        "summary": ep_in["summary"],
        "headlines": ep_in["headlines"],
        "transcript": ep_in["script"],
        "publishedAt": published,
        "duration": duration,
        "sizeBytes": len(audio),
        "audioURL": f"{base}/episodes/{mp3.name}",
    }

    episodes = [e for e in index["episodes"] if e["id"] != args.date] + [episode]
    episodes.sort(key=lambda e: e["id"], reverse=True)
    if KEEP_EPISODES > 0:
        for old in episodes[KEEP_EPISODES:]:
            (EPISODES_DIR / f"{old['id']}.mp3").unlink(missing_ok=True)
        episodes = episodes[:KEEP_EPISODES]
    index = {**index, "podcast": index.get("podcast", PODCAST),
             "updatedAt": now.isoformat(timespec="seconds"), "episodes": episodes}
    (FEED_DIR / "episodes.json").write_text(json.dumps(index, ensure_ascii=False, indent=2))
    write_rss(index, base)

    if not args.no_push:
        git("add", "-A")
        git("commit", "-m", f"Aflevering {args.date}: {ep_in['title']}")
        git("push", "origin", "HEAD")
        print(f"Gepubliceerd: {episode['audioURL']}")


if __name__ == "__main__":
    main()
