#!/usr/bin/env python3
"""Fetch every banner URL in banners.csv until ImageKit serves a finished image.

A banner is ready when the response is HTTP 200, the content type is an image,
and the is-intermediate-response header is absent. AI transformations can
answer with a 200 "being prepared" page first, so a 200 by itself proves nothing.

A banner whose URL removes a background (e-bgremove) must not come back as a
JPEG. JPEG has no transparency, so the removed areas render solid black.

With --frame, a ready banner must also have the frame's pixel size. A layer that
is too big for the frame, such as an oversized product or a headline that does
not fit, makes ImageKit grow the canvas, so a wrong size means a broken layout.

  --banners    banners.csv written by build_banners.py
  --save-dir   optional folder to save each image into, for looking at them
  --frame      optional get_metadata XML of the frame, to check each banner's size

Exit code 0 when every banner is ready, not a JPEG with a removed background,
and the right size. 1 otherwise.
Standard library only.
"""
import argparse
import csv
import struct
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as ET
from pathlib import Path


def image_size(body):
    """Width and height read from the header of a WebP, PNG or JPEG, or None."""
    try:
        if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
            kind = body[12:16]
            if kind == b"VP8X":
                return (1 + int.from_bytes(body[24:27], "little"), 1 + int.from_bytes(body[27:30], "little"))
            if kind == b"VP8L":
                bits = int.from_bytes(body[21:25], "little")
                return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
            if kind == b"VP8 ":
                width, height = struct.unpack("<HH", body[26:30])
                return (width & 0x3FFF, height & 0x3FFF)
        if body[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", body[16:24])
        if body[:2] == b"\xff\xd8":
            position = 2
            while position + 9 < len(body):
                if body[position] != 0xFF:
                    position += 1
                    continue
                marker = body[position + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    height, width = struct.unpack(">HH", body[position + 5:position + 9])
                    return (width, height)
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    position += 2
                    continue
                position += 2 + struct.unpack(">H", body[position + 2:position + 4])[0]
    except (struct.error, IndexError):
        pass
    return None


def frame_size(path, frame_name):
    """Width and height of the frame in the saved get_metadata XML."""
    raw = Path(path).read_text(encoding="utf-8")
    start, end = raw.find("<"), raw.rfind(">")
    if start < 0 or end < 0:
        sys.exit("warm_banners: no XML found in " + str(path))
    root = ET.fromstring(raw[start:end + 1])
    frame = root
    if frame_name and root.get("name") != frame_name:
        frame = next((node for node in root.iter() if node.get("name") == frame_name), None)
        if frame is None:
            sys.exit('warm_banners: no frame named "' + frame_name + '" in ' + str(path))
    return (int(round(float(frame.get("width")))), int(round(float(frame.get("height")))))


def fetch(url, timeout):
    request = urllib.request.Request(url, headers={"User-Agent": "banner-warmup/1.0"})
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            return {
                "status": response.status,
                "type": response.headers.get("Content-Type", ""),
                "intermediate": response.headers.get("is-intermediate-response", "").lower() == "true",
                "error": response.headers.get("ik-error", ""),
                "bytes": len(body), "body": body, "seconds": time.time() - started,
            }
    except urllib.error.HTTPError as error:
        return {"status": error.code, "type": error.headers.get("Content-Type", ""), "intermediate": False,
                "error": error.headers.get("ik-error", "") or str(error.reason), "bytes": 0, "body": b"",
                "seconds": time.time() - started}
    except Exception as error:  # timeouts, DNS, connection resets
        return {"status": 0, "type": "", "intermediate": False, "error": str(error), "bytes": 0, "body": b"",
                "seconds": time.time() - started}


def warm(job, tries, wait, timeout):
    label, url = job
    result = None
    for attempt in range(1, tries + 1):
        result = fetch(url, timeout)
        ready = result["status"] == 200 and result["type"].startswith("image/") and not result["intermediate"]
        if ready or result["status"] in (400, 401, 403, 404):
            break
        time.sleep(wait)
    result.update({"label": label, "url": url, "attempts": attempt,
                   "ready": result["status"] == 200 and result["type"].startswith("image/") and not result["intermediate"]})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--banners", required=True)
    parser.add_argument("--save-dir")
    parser.add_argument("--frame", help="file holding the get_metadata XML of the frame; checks each banner's size")
    parser.add_argument("--frame-name", help="frame to use if the XML holds more than one")
    parser.add_argument("--tries", type=int, default=12)
    parser.add_argument("--wait", type=float, default=5.0, help="seconds between tries")
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    expected = frame_size(args.frame, args.frame_name) if args.frame else None

    with open(args.banners, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    jobs = []
    for index, row in enumerate(rows, 1):
        product = row["product_path"].rsplit("/", 1)[-1].rsplit(".", 1)[0]
        jobs.append(("{:02d}-{}-{}".format(index, row["offer_id"], product), row["banner_url"]))

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(lambda job: warm(job, args.tries, args.wait, args.timeout), jobs))

    save_dir = Path(args.save_dir) if args.save_dir else None
    if save_dir:
        save_dir.mkdir(parents=True, exist_ok=True)
    not_ready = 0
    wrong_size = 0
    black_box = 0
    for result in results:
        state = "ready" if result["ready"] else "NOT READY"
        note = ""
        if not result["ready"]:
            not_ready += 1
        elif "e-bgremove" in result["url"] and result["type"].split(";")[0].strip() == "image/jpeg":
            state = "BLACK BOX"
            black_box += 1
            note = " removed backgrounds render black in a JPEG; the URL needs an output format with transparency"
        elif expected:
            size = image_size(result["body"])
            note = " size={}".format("{}x{}".format(*size) if size else "unknown")
            if size != expected:
                state = "WRONG SIZE"
                wrong_size += 1
                note += " expected={}x{}".format(*expected)
        note += " intermediate" if result["intermediate"] else ""
        note += " " + result["error"] if result["error"] else ""
        print("{:10} {} http={} type={} bytes={} tries={} last={:.1f}s{}".format(
            state, result["label"], result["status"], result["type"] or "-", result["bytes"],
            result["attempts"], result["seconds"], note))
        if save_dir and result["ready"]:
            extension = result["type"].split("/")[-1].split(";")[0] or "img"
            (save_dir / (result["label"] + "." + extension)).write_bytes(result["body"])
    print("{} of {} banners ready".format(len(results) - not_ready, len(results)))
    if expected:
        print("{} of {} ready banners are not {}x{}".format(wrong_size, len(results) - not_ready, *expected))
    if black_box:
        print("{} of {} ready banners came back as JPEG with a removed background".format(
            black_box, len(results) - not_ready))
    sys.exit(1 if not_ready or wrong_size or black_box else 0)


if __name__ == "__main__":
    main()
