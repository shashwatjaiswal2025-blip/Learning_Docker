"""Benchmark the running Learning_Docker stack from its local Nginx endpoint.

Run from beside Learning_Docker with Python 3.12+ and Pillow:
    python -B benchmark_pipeline.py
The benchmark stores normal uploads and results in the app's MinIO volume.
"""

import io
import json
import math
import random
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from PIL import Image, ImageDraw

from stress_test import request

BASE = "http://127.0.0.1"
JOBS = 40
POLL_SECONDS = 0.05
COLORS = ("red", "lime", "blue")


def make_fixtures():
    rng = random.Random(7435)
    size = (1920, 1080)
    coarse = Image.frombytes("RGB", (96, 54), rng.randbytes(96 * 54 * 3))
    fine = Image.frombytes("RGB", size, rng.randbytes(1920 * 1080 * 3))
    texture = Image.blend(coarse.resize(size, Image.Resampling.BICUBIC), fine, 0.18)
    fixtures = []
    for color in COLORS:
        frame = texture.copy()
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0, 0, 240, 240), fill=color)
        draw.rectangle((1680, 840, 1919, 1079), fill="white")
        data = io.BytesIO()
        frame.save(data, format="JPEG", quality=88)
        fixtures.append((data.getvalue(), frame.convert("L").getpixel((100, 100))))
    return fixtures


def upload_request(payload, mime, filename):
    boundary = uuid4().hex
    header = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
              f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n')
    return Request(BASE + "/upload",
                   data=header.encode() + payload + f"\r\n--{boundary}--\r\n".encode(),
                   headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})


def run_job(index, fixtures):
    payload, gray = fixtures[index % len(fixtures)]
    upload = upload_request(payload, "image/jpeg", f"bench-{index}.jpg")
    start = time.monotonic()
    deadline = start + 60
    _, body = request("upload", upload, deadline, {201})
    ack = time.monotonic() - start
    job_id = json.loads(body)["job_id"]
    while True:
        status, body = request("status", f"{BASE}/images/{job_id}", deadline, {200, 202})
        if status == 200:
            break
        time.sleep(POLL_SECONDS)
    url = json.loads(body)["url"]
    if urlsplit(url).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Expected a local download URL")
    _, output = request("download", url, deadline, {200})
    with Image.open(io.BytesIO(output)) as image:
        image.load()
        if (image.format, image.mode, image.size) != ("JPEG", "L", (800, 450)):
            raise ValueError("Incorrect output format, mode or size")
        if abs(image.getpixel((50, 50)) - gray) > 3 or image.getpixel((750, 400)) < 252:
            raise ValueError("Incorrect output pixels")
    return {"job_id": job_id, "ack_s": ack, "end_to_end_s": time.monotonic() - start,
            "input_bytes": len(payload), "output_bytes": len(output)}


def expected_error(req, code):
    try:
        with urlopen(req, timeout=10) as response:
            raise RuntimeError(f"Expected {code}, got {response.status}")
    except HTTPError as error:
        with error:
            if error.code != code:
                raise


def failure_checks():
    expected_error(BASE + "/images/" + str(uuid4()), 404)
    expected_error(upload_request(b"plain text", "text/plain", "test.txt"), 400)
    deadline = time.monotonic() + 15
    _, body = request("upload", upload_request(b"invalid", "image/jpeg", "broken.jpg"),
                      deadline, {201})
    job_id = json.loads(body)["job_id"]
    while time.monotonic() < deadline:
        try:
            with urlopen(f"{BASE}/images/{job_id}", timeout=5) as response:
                if response.status != 202:
                    raise RuntimeError(f"Expected pending or failed, got {response.status}")
        except HTTPError as error:
            with error:
                if error.code == 400 and json.load(error).get("detail") == "Image processing failed.":
                    return
                raise
        time.sleep(POLL_SECONDS)
    raise RuntimeError("Corrupt image did not reach failure status")


def batch(clients, count, fixtures):
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=clients) as pool:
        results = list(pool.map(lambda index: run_job(index, fixtures), range(count)))
    return {"clients": clients, "jobs": results, "wall_s": time.monotonic() - start}


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def main():
    fixtures = make_fixtures()
    failure_checks()
    print("Passed: unknown job, invalid MIME type, corrupt image", flush=True)
    batch(4, 8, fixtures)
    runs = []
    for order in ((1, 4, 8), (4, 8, 1), (8, 1, 4)):
        for clients in order:
            run = batch(clients, JOBS, fixtures)
            runs.append(run)
            print(f"{clients} clients: {JOBS} verified in {run['wall_s']:.3f}s", flush=True)
    ids = [job["job_id"] for run in runs for job in run["jobs"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate job IDs")
    from pathlib import Path
    path = Path(__file__).with_name("benchmark-results-" + uuid4().hex[:8] + ".json")
    with path.open("x", encoding="utf-8") as output:
        json.dump({"jobs_per_run": JOBS, "poll_s": POLL_SECONDS, "warmup_jobs": 8,
                   "runs": runs}, output, indent=2)
    print(path)
    for clients in (1, 4, 8):
        group = [run for run in runs if run["clients"] == clients]
        jobs = [job for run in group for job in run["jobs"]]
        end = [job["end_to_end_s"] for job in jobs]
        ack = [job["ack_s"] for job in jobs]
        print(clients, "clients", len(jobs), "jobs", {
            "jobs/s": len(jobs) / sum(run["wall_s"] for run in group),
            "run_rates": [len(run["jobs"]) / run["wall_s"] for run in group],
            "ack_p50_ms": 1000 * statistics.median(ack), "ack_p95_ms": 1000 * p95(ack),
            "e2e_p50_ms": 1000 * statistics.median(end), "e2e_p95_ms": 1000 * p95(end),
            "input_bytes": sorted({job["input_bytes"] for job in jobs}),
            "output_bytes": sorted({job["output_bytes"] for job in jobs})})


if __name__ == "__main__":
    main()
