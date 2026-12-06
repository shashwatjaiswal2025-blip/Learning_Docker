#!/usr/bin/env python3
"""Exercise the local Learning_Docker stack from upload through JPEG download.

From the repository root, start the app with its documented MinIO credentials:
    docker compose -f Learning_Docker/compose.yml up -d --build

Install the test dependency in your Python environment and run:
    python -m pip install Pillow
    python stress_test.py --jobs 24 --concurrency 4

Each job uploads a generated 1024x512 PNG. Successful runs leave raw and
processed images in the app's MinIO volume. Use --port for a different local
Nginx API port. Exit status is 1 if any job fails.
"""

import argparse
import io
from http.client import HTTPException
import json
import math
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

from PIL import Image


def png_fixture(color):
    image = Image.new("RGB", (1024, 512), color)
    image.paste("white", (512, 0, 1024, 512))
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue(), image.convert("L").getpixel((0, 0))


def request(stage, req, deadline, accepted):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeError(f"{stage}: job timed out")
    try:
        with urlopen(req, timeout=remaining) as response:
            if response.status not in accepted:
                raise RuntimeError(f"{stage}: HTTP {response.status}")
            return response.status, response.read()
    except HTTPError as error:
        error.close()
        raise RuntimeError(f"{stage}: HTTP {error.code}") from None
    except (URLError, OSError, HTTPException, ValueError) as error:
        raise RuntimeError(f"{stage}: {type(error).__name__}") from None


def json_field(stage, body, key):
    try:
        value = json.loads(body)[key]
        if not isinstance(value, str) or not value:
            raise ValueError
        return value
    except (ValueError, KeyError, TypeError):
        raise RuntimeError(f"{stage}: invalid or missing {key}") from None


def verify_jpeg(data, expected_gray):
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if (image.format, image.mode, image.size) != ("JPEG", "L", (800, 400)):
                raise RuntimeError("download: incorrect JPEG format, mode or size")
            if abs(image.getpixel((200, 200)) - expected_gray) > 3 or image.getpixel((600, 200)) < 252:
                raise RuntimeError("download: pixel values differ from the uploaded image")
    except (OSError, ValueError):
        raise RuntimeError("download: invalid JPEG") from None


def run_job(base_url, index, fixture, timeout):
    png, expected_gray = fixture
    boundary = uuid4().hex
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="stress-{index}.png"\r\nContent-Type: image/png\r\n\r\n'
    ).encode() + png + f"\r\n--{boundary}--\r\n".encode()
    upload = Request(
        f"{base_url}/upload",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )

    started = time.monotonic()
    deadline = started + timeout
    _, body = request("upload", upload, deadline, {201})
    job_id = json_field("upload", body, "job_id")
    status_url = f"{base_url}/images/{quote(job_id, safe='')}"
    while True:
        status, body = request("status", status_url, deadline, {200, 202})
        if status == 200:
            break
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))
    url = json_field("status", body, "url")
    _, jpeg = request("download", url, deadline, {200})
    verify_jpeg(jpeg, expected_gray)
    elapsed = time.monotonic() - started
    if elapsed > timeout:
        raise RuntimeError("download: job timed out")
    return elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=80, help="local Nginx API port (default 80)")
    parser.add_argument("--jobs", type=int, default=24, help="total uploads (default 24)")
    parser.add_argument("--concurrency", type=int, default=4, help="jobs in flight (default 4)")
    parser.add_argument("--timeout", type=int, default=30, help="seconds allowed per job (default 30)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or min(args.jobs, args.concurrency, args.timeout) < 1:
        parser.error("use a valid port and positive job, concurrency and timeout values")

    fixtures = [png_fixture(color) for color in ("red", "green", "blue")]
    durations = []
    failures = Counter()
    base_url = f"http://127.0.0.1:{args.port}"
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=min(args.concurrency, args.jobs)) as pool:
        futures = [
            pool.submit(run_job, base_url, i, fixtures[i % len(fixtures)], args.timeout)
            for i in range(args.jobs)
        ]
        for future in as_completed(futures):
            try:
                durations.append(future.result())
            except RuntimeError as error:
                failures[str(error)] += 1

    elapsed = time.monotonic() - started
    print(f"{len(durations)}/{args.jobs} JPEGs verified in {elapsed:.2f}s "
          f"({len(durations) / elapsed:.2f} verified jobs/s)")
    if durations:
        durations.sort()
        p95 = durations[math.ceil(0.95 * len(durations)) - 1]
        print(f"Successful job latency: median {statistics.median(durations):.3f}s, p95 {p95:.3f}s")
    for reason, count in failures.most_common():
        print(f"{count} failed: {reason}", file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
