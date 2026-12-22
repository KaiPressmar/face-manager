#!/usr/bin/env python3
"""Build bundled print relief from the pinned Natural Earth SR_HR GeoTIFF.

Source: https://github.com/nvkelso/natural-earth-raster/tree/f04832c819e7a203d159dffe93cd9245332d6b33/10m_rasters/SR_HR
"""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image

TILE_SIZE = 1024
PACK_SIDE = 4
SOURCE = "natural-earth-sr-2.0.0"
SOURCE_SHA256 = "18d7e9171f860abd1108a5ac064946d15ad9b5b68d0644e97194e47ee4e93f5a"


def build_tiles(raster: Path, output: Path) -> None:
    digest = hashlib.sha256()
    with raster.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != SOURCE_SHA256:
        raise ValueError("Unexpected checksum for the pinned Natural Earth SR_HR.tif")
    # The pinned 21600 × 10800, one-arcminute EPSG:4326 raster is 233 MB uncompressed.
    Image.MAX_IMAGE_PIXELS = 234_000_000
    catalog = {}
    output.mkdir(parents=True, exist_ok=True)
    with Image.open(raster) as image:
        width, height = image.size
        if (width, height, image.mode) != (21600, 10800, "L"):
            raise ValueError("Unexpected Natural Earth raster dimensions or sample format")
        native_level = (height // TILE_SIZE).bit_length() - 1
        for level in range(native_level + 1):
            rows = 2**level
            columns = rows * 2
            for first_row in range(0, rows, PACK_SIDE):
                for first_column in range(0, columns, PACK_SIDE):
                    pack_name = f"{level}-{first_column // PACK_SIDE}-{first_row // PACK_SIDE}.bin"
                    with (output / pack_name).open("wb") as pack:
                        for column in range(first_column, min(first_column + PACK_SIDE, columns)):
                            for row in range(first_row, min(first_row + PACK_SIDE, rows)):
                                bounds = (
                                    width * column / columns,
                                    height * row / rows,
                                    width * (column + 1) / columns,
                                    height * (row + 1) / rows,
                                )
                                start = pack.tell()
                                with image.resize((TILE_SIZE, TILE_SIZE), Image.Resampling.LANCZOS, box=bounds) as tile:
                                    tile.save(pack, "WEBP", quality=83)
                                catalog[f"{level}/{column}/{row}"] = [pack_name, start, pack.tell() - start]
    (output / "manifest.json").write_text(
        json.dumps(
            {
                "source": SOURCE,
                "nativeLevel": native_level,
                "tiles": catalog,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raster", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build_tiles(args.raster, args.output)
