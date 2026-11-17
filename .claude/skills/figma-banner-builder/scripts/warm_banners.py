#!/usr/bin/env python3
"""Fetch every banner URL in banners.csv until ImageKit serves a finished image.

A banner is ready when the response is HTTP 200, the content type is an image,
and the is-intermediate-response header is absent. AI transformations can
answer with a 200 "being prepared" page first, so a 200 by itself proves nothing.

  --banners    banners.csv written by build_banners.py
  --save-dir   optional folder to save each image into, for looking at them

Exit code 0 when every banner is ready, 1 otherwise. Standard library only.
"""
import argparse
import csv
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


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
    parser.add_argument("--tries", type=int, default=12)
    parser.add_argument("--wait", type=float, default=5.0, help="seconds between tries")
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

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
    for result in results:
        state = "ready" if result["ready"] else "NOT READY"
        if not result["ready"]:
            not_ready += 1
        note = " intermediate" if result["intermediate"] else ""
        note += " " + result["error"] if result["error"] else ""
        print("{:9} {} http={} type={} bytes={} tries={} last={:.1f}s{}".format(
            state, result["label"], result["status"], result["type"] or "-", result["bytes"],
            result["attempts"], result["seconds"], note))
        if save_dir and result["ready"]:
            extension = result["type"].split("/")[-1].split(";")[0] or "img"
            (save_dir / (result["label"] + "." + extension)).write_bytes(result["body"])
    print("{} of {} banners ready".format(len(results) - not_ready, len(results)))
    sys.exit(1 if not_ready else 0)


if __name__ == "__main__":
    main()
