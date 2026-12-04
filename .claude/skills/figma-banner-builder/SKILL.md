---
name: figma-banner-builder
description: Build on-brand banner URLs from one Figma frame, an offers CSV and the assets in the ImageKit DAM. Use when the user gives a Figma frame link and an offers CSV and wants banners, a banners.csv, or a contact sheet.
---

# Figma banner builder

## How it works

1. Read the Figma frame once. Its layer names say where the product, logo
   and text go.
2. Ask the DAM which metadata fields exist. Nothing about fields is
   stored here.
3. For each offer, search the DAM for matching products and the brand's
   logo, showing every query before running it.
4. Fill one ImageKit URL template per match. The URL is the banner.
5. Write `banners.csv`, `failed-rows.csv` and `contact-sheet.html`.
6. Fetch every banner and look at the result.

An offer with no matching product, or no logo, fails loudly. It is never
filled with something close.

## Inputs

| Input | Notes |
| --- | --- |
| Figma frame | A link with a `node-id`, or a file key plus node id. **Required.** |
| Offers CSV | Columns `offer_id, campaign, brand, gender, garment_type, headline, price, cta`. **Default:** `offers.csv` |
| Offer limit | "First N offers" for a dry run. **Default:** all rows |
| Output folder | **Default:** `banner-output/` |

## Tools

- Figma MCP: `get_metadata`. If the server asks for `create_session`
  before file tools, call that first with the file key.
- ImageKit DAM MCP: `list_custom_metadata_fields`, `search_media_library`.
- This skill's scripts, in `scripts/` next to this file.

These are the tool names on the live servers as of 2026-11-10. If a call
fails as unknown, check the live tool list instead of guessing.

## Steps

### 1. Read the frame, once

Call `get_metadata` on the frame node. Save the XML exactly as returned
to `<output folder>/frame.xml`. Make no other Figma call in the run.

The frame must have six direct child layers named `background`,
`product`, `logo`, `headline`, `price` and `cta`, and `cta` must contain
a text layer named `cta-label`. The build script stops and names any
layer that is missing. Tell the user and stop; do not guess positions.

### 2. Find the frame's background in the DAM

The background is the frame's `background` layer, exported and uploaded
as `/templates/<frame name>-bg.png`. Find it with `search_media_library`:

- `path`: `/templates`
- `searchQuery`: `type = "file" AND name = "<frame name>-bg.png"`

Use the result's `url` with the query string removed. If nothing comes
back, stop and tell the user the background has not been uploaded.

### 3. Discover the metadata fields

Call `list_custom_metadata_fields`. The offers CSV has three targeting
columns: `brand`, `gender`, `garment_type`. For each one, find the field
whose `name` or `label` matches, ignoring case, spaces and underscores.
Use that field's `name` in queries as `"customMetadata.<name>"`.

If a targeting column has no matching field, stop and report which one.
Use no other field for anything.

### 4. Search, showing each query first

For every offer row, in CSV order, print the query and then run it.

Products, with `search_media_library`:

- `path`: `/products`
- `searchQuery`: `type = "file" AND "customMetadata.<brand field>" = "<brand>" AND "customMetadata.<gender field>" = "<gender>" AND "customMetadata.<garment field>" = "<garment_type>"`
- `sort`: `ASC_NAME`, `limit`: `3`

Logo, once per brand and reused for that brand's other offers:

- `path`: `/logos`
- `searchQuery`: `type = "file" AND "customMetadata.<brand field>" = "<brand>"`
- `sort`: `ASC_NAME`, `limit`: `1`

Keep each result's `filePath`. Up to 3 products per offer.

### 5. Write the matches file

Save `<output folder>/matches.json`:

```json
{
  "background_url": "https://ik.imagekit.io/<id>/templates/banner-1200x400-bg.png",
  "offers": [
    {
      "offer_id": "o01",
      "product_query": {"path": "/products", "searchQuery": "..."},
      "products": ["/products/a.png", "/products/b.png", "/products/c.png"],
      "logo_query": {"path": "/logos", "searchQuery": "..."},
      "logo": "/logos/falcon-logo.png"
    }
  ]
}
```

An offer with no products has `"products": []`. A brand with no logo has
`"logo": null`. Include only the offers searched in this run.

### 6. Build the outputs

```bash
python3 .claude/skills/figma-banner-builder/scripts/build_banners.py --frame <output folder>/frame.xml --offers offers.csv --matches <output folder>/matches.json --out-dir <output folder>
```

It writes one row per banner to `banners.csv`, one row per failed offer
with a `reason` to `failed-rows.csv`, and `contact-sheet.html` with the
banners grouped by offer and the failed rows at the end. It makes no
network calls.

### 7. Warm the banners and look at them

```bash
python3 .claude/skills/figma-banner-builder/scripts/warm_banners.py --banners <output folder>/banners.csv --save-dir <output folder>/images --frame <output folder>/frame.xml
```

A banner's first fetch can take 10 seconds or more while ImageKit
removes backgrounds. Re-run until it reports every banner ready.

With `--frame`, the script also checks that every banner has the frame's
pixel size. A layer that is too big for the frame, such as a headline that
does not fit, makes ImageKit grow the canvas, so a banner marked
`WRONG SIZE` has a broken layout. Open it, say what is wrong and report it
as a failure. Do not edit its URL.

A banner marked `BLACK BOX` came back as a JPEG even though its URL
removes a background, so the removed areas render solid black. Report it
as a failure too.

These checks do not replace looking. Then
open saved images, at least one per offer, and check: product inside its
slot and not cropped, logo legible, text inside the frame.

### 8. Report

Give the counts (offers searched, banners, failed rows), each failed
row with its reason, and the paths of the three output files.

## Rules

- **Never loosen a search.** If a query returns nothing, the offer
  fails. Do not retry it with a clause removed, a different operator, a
  different path or a similar value. Gender and garment type are never
  dropped.
- **Show every query before running it.**
- **A missing product or a missing logo fails the whole row**, with the
  reason in `failed-rows.csv`. Never substitute another asset.
- **Products come from `/products` and logos from `/logos`.** They are
  told apart by path, not by any field.
- **Never hand-write or edit transformation syntax.** The URL comes from
  `url-template.txt`, filled by the script.
- **A 200 is not proof.** Look at the image.
- **One Figma read per run.**

## Banner URL template

`url-template.txt`, next to this file, is the template the script fills.
It was generated with the DevTools `transformation_builder` against the
real background upload on 2026-11-10 and verified by fetching and
looking at the banners.

The builder's output for one offer on the 1200x400 frame, with the
account ID replaced by a placeholder:

```text
https://ik.imagekit.io/your_imagekit_id/templates/banner-1200x400-bg.png?tr=l-image,i-products@@falcon-running-shoe-men-black-and-white.png,e-bgremove:w-340,h-340,c-at_max,lxc-930,lyc-200,l-end:l-image,i-logos@@falcon-logo.png,lx-64,ly-40,e-bgremove:w-180,h-60,c-at_max,l-end:l-text,i-Built%20for%20your%20fastest%20mile,lx-64,ly-132,fs-38,ff-Montserrat,tg-b,co-0B1B36,l-end:l-text,ie-MjAlIG9mZg%3D%3D,lx-64,ly-194,fs-56,ff-Montserrat,tg-b,co-0450D5,l-end:l-text,i-Shop%20now,lx-64,ly-300,fs-18,ff-Roboto,pa-15_32,tg-b,bg-0450D5,r-8,co-FFFFFF,l-end:f-png
```

A second builder run gave the final step used in the template,
`f-webp,q-90`, which is smaller and cleaner than `f-png`.

`url-template.txt` is that string with the changing values replaced by
placeholders.

Filled per offer:

| Placeholder | Value |
| --- | --- |
| `{PRODUCT_INPUT}`, `{LOGO_INPUT}` | `i-` plus the DAM path with no leading slash and `/` as `@@`. If the path has characters other than letters, digits, `@`, `.`, `_`, `-`, the builder's encoded form instead: `ie-` plus base64, percent-encoded |
| `{HEADLINE_INPUT}`, `{PRICE_INPUT}`, `{CTA_INPUT}` | Letters, digits and spaces only: `i-` plus the percent-encoded text. Anything else, such as `%` or `$`: `ie-` plus base64, percent-encoded. `20% off` becomes `ie-MjAlIG9mZg%3D%3D` |

Filled per frame, from the `get_metadata` XML:

| Placeholder | Value |
| --- | --- |
| `{BG_URL}` | The background's delivery URL from step 2 |
| `{PW}`, `{PH}` | Width and height of `product` |
| `{PXC}`, `{PYC}` | Centre of `product`: x + width / 2, y + height / 2 |
| `{LX}`, `{LY}`, `{LW}`, `{LH}` | x, y, width and height of `logo` |
| `{HX}`, `{HY}`, `{RX}`, `{RY}`, `{CX}`, `{CY}` | x and y of `headline`, `price` and `cta` |
| `{CPX}`, `{CPY}` | x and y of `cta-label` inside `cta`: the button's padding |
| `{HFS}`, `{RFS}` | Height of `headline` and `price` divided by 1.5 |
| `{CFS}` | Height of `cta-label` divided by 1.22 |

Why each part is there:

- `:f-webp,q-90` at the very end is required. Without an output format
  that supports transparency, ImageKit delivers JPEG and the area
  removed by `e-bgremove` inside each layer renders solid black.
- `c-at_max` fits the cut-out inside the slot without cropping. It is a
  value of `c`, never of `cm`.
- Image layers are trimmed by default, so each cut-out is cropped to
  its subject before it is fitted to the slot.
- `get_metadata` returns positions and sizes only. Font sizes are
  derived from layer heights. Fonts, colours and the button radius are
  constants in the template. Poppins and Inter are not built into
  ImageKit; Montserrat and Roboto are the closest built-ins.
