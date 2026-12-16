"""What the built program runs. PyInstaller needs a script, and `pittari/__main__.py` imports relatively."""

import multiprocessing
import os
import sys


def self_test() -> int:
    """Loads every part that isn't plain Python, so a build with a missing library fails here, not for a user.

    `npm/build.py` runs this on the exact files it is about to package. Nothing on this computer is read.
    """
    import io
    import tempfile
    from concurrent.futures import ProcessPoolExecutor
    from pathlib import Path

    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    import zstandard as zstd
    from PIL import Image, ImageDraw

    from pittari import cardimage, rubric, schema  # noqa: F401  (schema builds Arrow types as it loads)

    assert rubric.bundled().version

    # What the packager does: write Parquet with zstd, read it back in batches, keep some rows.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "rows.parquet"
        table = pa.table({"agent": ["a", "b", "c"], "session_id": ["1", "2", "3"]})
        with pq.ParquetWriter(path, table.schema, compression="zstd") as writer:
            writer.write_table(table)
        wanted = pa.array(["a\x1f1", "c\x1f3"], pa.string())
        kept = 0
        for batch in pq.ParquetFile(path).iter_batches():
            key = pc.binary_join_element_wise(batch["agent"], batch["session_id"], "\x1f")
            kept += batch.filter(pc.is_in(key, value_set=wanted)).num_rows
        assert kept == 2, kept

    packed = io.BytesIO()
    with zstd.ZstdCompressor(level=6, threads=-1).stream_writer(packed, closefd=False) as out:
        out.write(b"made up " * 100)
    assert zstd.ZstdDecompressor().decompressobj().decompress(packed.getvalue()) == b"made up " * 100

    # The fonts are WOFF2 files with a weight axis, which needs FreeType, Brotli and HarfBuzz.
    image = Image.new("RGB", (200, 60))
    draw = ImageDraw.Draw(image)
    for family in ("bricolage-grotesque", "geist", "geist-mono"):
        draw.text((4, 4), "Pittari 68", font=cardimage._font(family, 600, 20), fill="white")
    png = io.BytesIO()
    image.save(png, "PNG")
    assert png.getvalue().startswith(b"\x89PNG") and image.getbbox()

    # Cleaning files for an upload uses worker processes. In a built program each worker is this
    # program started again, which only works because of freeze_support() below.
    with ProcessPoolExecutor(2) as pool:
        assert [f.result(timeout=60) for f in [pool.submit(rubric.hours_score, h) for h in (1.0, 40.0)]] == [
            rubric.hours_score(1.0),
            rubric.hours_score(40.0),
        ]

    # https needs certificates the build carries or the system's own; see client.tls().
    import ssl

    from pittari import client

    context = client.tls()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    if type(context) is ssl.SSLContext:
        assert context.cert_store_stats()["x509_ca"] > 0, "no certificates to trust"
    # Set by hand to try a real connection, e.g. PITTARI_SELF_TEST_URL=https://api.pittari.com/health
    if url := os.environ.get("PITTARI_SELF_TEST_URL"):
        import urllib.request

        with urllib.request.urlopen(url, timeout=15, context=context) as r:
            assert r.status == 200, r.status

    print("self-test passed")
    return 0


if __name__ == "__main__":
    # Must come first: a worker process is this program started again, and this is where it turns off.
    multiprocessing.freeze_support()
    if os.environ.get("PITTARI_SELF_TEST") == "1":
        sys.exit(self_test())
    from pittari.cli import main

    sys.exit(main())
