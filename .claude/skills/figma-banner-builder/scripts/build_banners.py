#!/usr/bin/env python3
"""Fill the banner URL template for every matched product and write the outputs.

Inputs (all produced earlier in the skill run, none fetched here):
  --frame       the get_metadata XML for the banner frame, saved to a file
  --offers      the offers CSV
  --matches     JSON with the background URL and, per offer, the product and
                logo paths the DAM searches returned
  --out-dir     where to write banners.csv, failed-rows.csv, contact-sheet.html

This script makes no network calls. Python 3.9+, standard library only.
"""
import argparse
import base64
import csv
import html
import json
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

REQUIRED_LAYERS = ["background", "product", "logo", "headline", "price", "cta"]
CTA_LABEL = "cta-label"
# get_metadata returns sizes but not font sizes. In the template frames a text
# layer's height is its font size times the font's line height.
TEXT_LINE_HEIGHT = 1.5    # headline and price
LABEL_LINE_HEIGHT = 1.22  # button label
TARGETING = ["brand", "gender", "garment_type"]
COPY = ["headline", "price", "cta"]
SAFE_PATH = re.compile(r"[A-Za-z0-9@._-]+")
SAFE_TEXT = re.compile(r"[A-Za-z0-9 ]+")


def fail(message):
    sys.exit("build_banners: " + message)


def read_frame(path, frame_name):
    raw = Path(path).read_text(encoding="utf-8")
    start, end = raw.find("<"), raw.rfind(">")
    if start < 0 or end < 0:
        fail("no XML found in " + str(path))
    try:
        root = ET.fromstring(raw[start:end + 1])
    except ET.ParseError as error:
        fail("could not parse the frame XML: " + str(error))
    frame = root
    if frame_name and root.get("name") != frame_name:
        frame = next((node for node in root.iter() if node.get("name") == frame_name), None)
        if frame is None:
            fail('no frame named "' + frame_name + '" in ' + str(path))
    layers = {child.get("name"): child for child in frame}
    missing = [name for name in REQUIRED_LAYERS if name not in layers]
    if missing:
        fail('frame "' + str(frame.get("name")) + '" is missing layers: ' + ", ".join(missing))
    label = next((child for child in layers["cta"] if child.get("name") == CTA_LABEL), None)
    if label is None:
        fail('the "cta" layer has no child named "' + CTA_LABEL + '"')

    def box(node):
        return {key: float(node.get(key)) for key in ("x", "y", "width", "height")}

    product, logo = box(layers["product"]), box(layers["logo"])
    headline, price, cta, cta_label = box(layers["headline"]), box(layers["price"]), box(layers["cta"]), box(label)
    whole = lambda value: str(int(round(value)))
    geometry = {
        "PW": whole(product["width"]), "PH": whole(product["height"]),
        "PXC": whole(product["x"] + product["width"] / 2),
        "PYC": whole(product["y"] + product["height"] / 2),
        "LX": whole(logo["x"]), "LY": whole(logo["y"]),
        "LW": whole(logo["width"]), "LH": whole(logo["height"]),
        "HX": whole(headline["x"]), "HY": whole(headline["y"]),
        "HFS": whole(headline["height"] / TEXT_LINE_HEIGHT),
        "RX": whole(price["x"]), "RY": whole(price["y"]),
        "RFS": whole(price["height"] / TEXT_LINE_HEIGHT),
        "CX": whole(cta["x"]), "CY": whole(cta["y"]),
        "CFS": whole(cta_label["height"] / LABEL_LINE_HEIGHT),
        "CPX": whole(cta_label["x"]), "CPY": whole(cta_label["y"]),
    }
    size = (int(round(float(frame.get("width")))), int(round(float(frame.get("height")))))
    return frame.get("name"), size, geometry


def encoded(value):
    """Base64, then percent-encode: the form ImageKit's ie- input expects."""
    return urllib.parse.quote(base64.b64encode(value.encode("utf-8")).decode("ascii"), safe="")


def image_input(dam_path):
    layer_path = dam_path.lstrip("/").replace("/", "@@")
    if SAFE_PATH.fullmatch(layer_path):
        return "i-" + layer_path
    return "ie-" + encoded(layer_path)


def text_input(text):
    if SAFE_TEXT.fullmatch(text):
        return "i-" + urllib.parse.quote(text, safe="")
    return "ie-" + encoded(text)


def banner_url(template, background_url, geometry, offer, product_path, logo_path):
    values = dict(geometry)
    values.update({
        "BG_URL": background_url,
        "PRODUCT_INPUT": image_input(product_path),
        "LOGO_INPUT": image_input(logo_path),
        "HEADLINE_INPUT": text_input(offer["headline"]),
        "PRICE_INPUT": text_input(offer["price"]),
        "CTA_INPUT": text_input(offer["cta"]),
    })
    url = template
    for key, value in values.items():
        url = url.replace("{" + key + "}", value)
    left = re.findall(r"\{[A-Z_]+\}", url)
    if left:
        fail("template placeholders with no value: " + ", ".join(sorted(set(left))))
    return url


def targeting_text(offer):
    return ", ".join(key + "=" + offer[key] for key in TARGETING)


def contact_sheet(frame_name, size, groups, failed, total_offers):
    width, height = size
    banners = sum(len(group["banners"]) for group in groups)
    e = html.escape
    parts = []
    for group in groups:
        offer = group["offer"]
        cards = "".join(
            '<figure><a href="{u}"><img src="{u}" alt="{alt}" width="{w}" height="{h}" loading="lazy"></a>'
            "<figcaption>{name}</figcaption></figure>".format(
                u=e(item["url"], quote=True), alt=e(offer["headline"] + ", " + item["name"], quote=True),
                w=width, h=height, name=e(item["name"]))
            for item in group["banners"])
        parts.append(
            '<section><h2><span class="id">{id}</span> {headline} <span class="price">{price}</span></h2>'
            '<p class="meta">{campaign} · {target} · {n} banner{s}</p><div class="grid">{cards}</div></section>'.format(
                id=e(offer["offer_id"]), headline=e(offer["headline"]), price=e(offer["price"]),
                campaign=e(offer["campaign"]), target=e(targeting_text(offer)), n=len(group["banners"]),
                s="" if len(group["banners"]) == 1 else "s", cards=cards))
    failed_html = ""
    if failed:
        rows = "".join(
            '<div class="failed"><h3><span class="id">{id}</span> {headline} <span class="price">{price}</span></h3>'
            '<p class="meta">{campaign} · {target}</p><p class="reason">{reason}</p></div>'.format(
                id=e(row["offer_id"]), headline=e(row["headline"]), price=e(row["price"]),
                campaign=e(row["campaign"]), target=e(targeting_text(row)), reason=e(row["reason"]))
            for row in failed)
        failed_html = '<section><h2 class="failed-title">Failed rows</h2><p class="meta">No banner was built for these offers.</p>' + rows + "</section>"
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Banner contact sheet</title>
<style>
  :root {{ --azure: #0450D5; --space: #0B1B36; --tint: #E1EAFF; --muted: #5b6b85; --border: #d6def0; --fail: #B42318; --fail-bg: #FEF3F2; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 32px 16px 80px; background: #f7f9fe; color: var(--space);
    font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }}
  main {{ max-width: 1320px; margin: 0 auto; }}
  h1 {{ font-size: 28px; margin: 0 0 6px; }}
  .summary {{ margin: 0 0 8px; color: var(--muted); font-size: 15px; }}
  .summary strong {{ color: var(--space); }}
  section {{ margin-top: 40px; }}
  h2 {{ font-size: 18px; margin: 0 0 4px; }}
  h3 {{ font-size: 16px; margin: 0 0 4px; }}
  .id {{ display: inline-block; background: var(--tint); color: var(--azure); border-radius: 4px; padding: 1px 7px;
    font: 600 13px ui-monospace, SFMono-Regular, Menlo, monospace; margin-right: 6px; vertical-align: 2px; }}
  .price {{ color: var(--azure); margin-left: 6px; }}
  .meta {{ margin: 0 0 12px; color: var(--muted); font-size: 13px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); gap: 16px; }}
  figure {{ margin: 0; background: #fff; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }}
  figure img {{ display: block; width: 100%; height: auto; aspect-ratio: {width} / {height}; background: var(--tint); }}
  figcaption {{ padding: 8px 12px; font: 12px ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--muted);
    border-top: 1px solid var(--border); overflow-wrap: anywhere; }}
  .failed-title {{ color: var(--fail); }}
  .failed {{ background: var(--fail-bg); border: 1px solid #FDA29B; border-radius: 8px; padding: 16px; margin-top: 12px; }}
  .failed .id {{ background: #FEE4E2; color: var(--fail); }}
  .reason {{ margin: 0; font-weight: 600; color: var(--fail); }}
</style>
</head>
<body>
<main>
  <h1>Banner contact sheet</h1>
  <p class="summary"><strong>{banners}</strong> banner{bs} from <strong>{built}</strong> of {total} offers ·
    <strong>{nfailed}</strong> failed row{fs} · frame <strong>{frame}</strong> ({width}×{height})</p>
  {body}
  {failed}
</main>
</body>
</html>
""".format(banners=banners, bs="" if banners == 1 else "s", built=len(groups), total=total_offers,
           nfailed=len(failed), fs="" if len(failed) == 1 else "s", frame=e(str(frame_name)),
           width=width, height=height, body="\n  ".join(parts), failed=failed_html)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--frame", required=True, help="file holding the get_metadata XML of the frame")
    parser.add_argument("--frame-name", help="frame to use if the XML holds more than one")
    parser.add_argument("--offers", required=True, help="offers CSV")
    parser.add_argument("--matches", required=True, help="JSON of search results per offer")
    parser.add_argument("--out-dir", required=True, help="output folder")
    parser.add_argument("--template", default=str(Path(__file__).resolve().parent.parent / "url-template.txt"))
    args = parser.parse_args()

    template = Path(args.template).read_text(encoding="utf-8").strip()
    frame_name, size, geometry = read_frame(args.frame, args.frame_name)

    with open(args.offers, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        offers = list(reader)
    needed = ["offer_id", "campaign"] + TARGETING + COPY
    absent = [name for name in needed if name not in columns]
    if absent:
        fail("offers CSV is missing columns: " + ", ".join(absent))

    matches = json.loads(Path(args.matches).read_text(encoding="utf-8"))
    background_url = (matches.get("background_url") or "").split("?")[0]
    if not background_url.startswith("https://"):
        fail("matches JSON needs background_url, the https delivery URL of the frame's background")
    by_offer = {entry["offer_id"]: entry for entry in matches.get("offers", [])}

    groups, failed, banner_rows = [], [], []
    for offer in offers:
        entry = by_offer.get(offer["offer_id"])
        if entry is None:
            continue  # offer not searched in this run (for example a dry run on the first rows)
        products = entry.get("products") or []
        logo = entry.get("logo")
        if not products:
            reason = "No product in /products matches " + targeting_text(offer)
        elif not logo:
            reason = "No logo in /logos for brand=" + offer["brand"]
        else:
            reason = None
        if reason:
            row = dict(offer)
            row["reason"] = reason
            failed.append(row)
            continue
        group = {"offer": offer, "banners": []}
        for product in products[:3]:
            url = banner_url(template, background_url, geometry, offer, product, logo)
            row = {key: offer[key] for key in needed}
            row.update({"product_path": product, "logo_path": logo, "banner_url": url})
            banner_rows.append(row)
            group["banners"].append({"url": url, "name": product.rsplit("/", 1)[-1]})
        groups.append(group)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "banners.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=needed + ["product_path", "logo_path", "banner_url"])
        writer.writeheader()
        writer.writerows(banner_rows)
    with open(out / "failed-rows.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns + ["reason"])
        writer.writeheader()
        writer.writerows(failed)
    searched = len(groups) + len(failed)
    (out / "contact-sheet.html").write_text(
        contact_sheet(frame_name, size, groups, failed, searched), encoding="utf-8")

    print("frame: {} ({}x{})".format(frame_name, size[0], size[1]))
    print("offers searched: {} of {} in the CSV".format(searched, len(offers)))
    print("banners: {}".format(len(banner_rows)))
    print("failed rows: {}".format(len(failed)))
    for row in failed:
        print("  {}: {}".format(row["offer_id"], row["reason"]))
    print("wrote: {}".format(", ".join(str(out / name) for name in ("banners.csv", "failed-rows.csv", "contact-sheet.html"))))


if __name__ == "__main__":
    main()
