#!/usr/bin/env python3
"""Nabewerking na elke nieuwe aflevering. Draai vanuit de root van de repo:

    python3 tools/postprocess.py

Wat het doet (idempotent, alleen standaardbibliotheek + ffmpeg):
  1. Voegt aan elke aflevering in episodes.json een `envelope` toe (stemniveau,
     10 waarden per seconde, base64 van bytes 0-255) als die nog ontbreekt.
     De web-app gebruikt dat voor de golfvorm en de bewegende bol, zodat hij de
     mp3 niet nog een keer hoeft te downloaden om het zelf uit te rekenen.
  2. Schrijft per aflevering het transcript naar episodes/<id>.txt.
  3. Schrijft feed.xml opnieuw uit episodes.json, met headlines en transcript.

Roep dit aan nadat de generator episodes.json en de mp3 heeft geschreven en
vóór de commit.
"""
import base64
import json
import math
import os
import subprocess
import sys
from array import array
from datetime import datetime
from email.utils import format_datetime
from html import escape

BASE_URL = 'https://rappar64.github.io/ai-nieuws-podcast'
RATE = 10          # envelope-waarden per seconde
SAMPLE_RATE = 8000  # genoeg voor een volumecurve


def envelope(mp3_path):
    pcm = subprocess.run(
        ['ffmpeg', '-v', 'error', '-i', mp3_path, '-ac', '1', '-ar', str(SAMPLE_RATE), '-f', 's16le', '-'],
        check=True, capture_output=True).stdout
    data = array('h')
    data.frombytes(pcm[: len(pcm) // 2 * 2])
    if sys.byteorder == 'big':
        data.byteswap()
    win = SAMPLE_RATE // RATE
    out = bytearray()
    for a in range(0, len(data), win):
        chunk = data[a:a + win]
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk)) / 32768
        db = 20 * math.log10(rms + 1e-9)
        v = min(1.0, max(0.0, (db + 45) / 40)) ** 1.6  # zelfde curve als index.html
        out.append(round(v * 255))
    return base64.b64encode(bytes(out)).decode('ascii')


def mp3_path_for(ep):
    return os.path.join('episodes', ep['audioURL'].rsplit('/', 1)[-1])


def cdata(s):
    return '<![CDATA[' + s.replace(']]>', ']]]]><![CDATA[>') + ']]>'


def item_xml(ep):
    pub = datetime.fromisoformat(ep['publishedAt'])
    heads = ep.get('headlines') or []
    html = f"<p>{escape(ep.get('summary', ''))}</p>"
    if heads:
        html += '<ol>' + ''.join(f'<li>{escape(h)}</li>' for h in heads) + '</ol>'
    if ep.get('transcript'):
        paras = [p.strip() for p in ep['transcript'].split('\n') if p.strip()]
        html += '<h3>Transcript</h3>' + ''.join(f'<p>{escape(p)}</p>' for p in paras)
    lines = [
        '    <item>',
        f"      <title>{escape(ep['title'], quote=False)}</title>",
        f"      <description>{escape(ep.get('summary', ''), quote=False)}</description>",
        f'      <content:encoded>{cdata(html)}</content:encoded>',
        f"      <guid isPermaLink=\"false\">{escape(ep['id'])}</guid>",
        f'      <pubDate>{format_datetime(pub)}</pubDate>',
        f"      <enclosure url=\"{escape(ep['audioURL'])}\" length=\"{int(float(ep['sizeBytes']))}\" type=\"audio/mpeg\"/>",
        f"      <itunes:duration>{int(float(ep['duration']))}</itunes:duration>",
    ]
    if ep.get('transcript'):
        lines.append(f"      <podcast:transcript url=\"{BASE_URL}/episodes/{escape(ep['id'])}.txt\" type=\"text/plain\" language=\"nl\"/>")
    lines.append('    </item>')
    return '\n'.join(lines)


def feed_xml(feed):
    p = feed['podcast']
    eps = sorted(feed['episodes'], key=lambda e: e['publishedAt'], reverse=True)
    head = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:podcast="https://podcastindex.org/namespace/1.0">
  <channel>
    <title>{escape(p['title'], quote=False)}</title>
    <link>{BASE_URL}</link>
    <language>{escape(p.get('language', 'nl'))}</language>
    <description>{escape(p.get('description', ''), quote=False)}</description>
    <itunes:author>{escape(p.get('author', ''), quote=False)}</itunes:author>
    <itunes:image href="{BASE_URL}/cover.png"/>
    <itunes:category text="Technology"/>"""
    return head + '\n' + '\n'.join(item_xml(e) for e in eps) + '\n  </channel>\n</rss>\n'


def main():
    with open('episodes.json', encoding='utf-8') as f:
        feed = json.load(f)

    for ep in feed['episodes']:
        mp3 = mp3_path_for(ep)
        if not ep.get('envelope') and os.path.exists(mp3):
            print('envelope', ep['id'], file=sys.stderr)
            ep['envelope'] = envelope(mp3)
            ep['envelopeRate'] = RATE
        if ep.get('transcript'):
            txt = os.path.join('episodes', ep['id'] + '.txt')
            body = ep['transcript'].strip() + '\n'
            if not os.path.exists(txt) or open(txt, encoding='utf-8').read() != body:
                with open(txt, 'w', encoding='utf-8') as f:
                    f.write(body)

    # Transcripts van verwijderde afleveringen opruimen.
    ids = {ep['id'] for ep in feed['episodes']}
    for name in os.listdir('episodes'):
        if name.endswith('.txt') and name[:-4] not in ids:
            os.remove(os.path.join('episodes', name))

    with open('episodes.json', 'w', encoding='utf-8') as f:
        json.dump(feed, f, indent=2, ensure_ascii=False)
    with open('feed.xml', 'w', encoding='utf-8') as f:
        f.write(feed_xml(feed))


if __name__ == '__main__':
    main()
