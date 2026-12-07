import io
import json
import boto3
import redis
import os
import time
from PIL import Image, ImageOps
from dotenv import load_dotenv

load_dotenv()

s3 = boto3.client(
    "s3",
    endpoint_url=os.environ["MINIO_URL"],
    aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID"),
    aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY"),
)

redis_client = redis.StrictRedis(
    host=os.environ.get("REDIS_HOST"),
    port=int(os.environ.get("REDIS_PORT", 6379)),
    db=0,
    decode_responses=True,
    socket_timeout=10,
)


BUCKET_NAME = "images"

def process_image(job_id:str,object_key:str):
    print("Processing:" \
            "Jobid:",job_id,"Object Key:",object_key)
    raw_buffer = io.BytesIO()
    s3.download_fileobj(BUCKET_NAME, object_key, raw_buffer)
    raw_buffer.seek(0)

    with Image.open(raw_buffer) as img:
        img=img.convert("RGB")
        img.thumbnail((800,800))
        img= ImageOps.grayscale(img)

        processed_buffer=io.BytesIO()
        

        processed_key=f"processed/{job_id}.jpg"
        img.save(processed_buffer,format="JPEG",quality = 85)
        processed_buffer.seek(0)
        s3.upload_fileobj(processed_buffer, BUCKET_NAME, processed_key,ExtraArgs={"ContentType":"image/jpeg"})
        redis_client.set(f"status:{job_id}","completed",ex=3600)

def run_worker():
    print("Worker active")
    while True:

        try:
            result = redis_client.brpop("image_jobs",timeout=5)
        except (
            redis.exceptions.TimeoutError,
            redis.exceptions.ConnectionError,
        ) as e:
            print(f"Redis connection error while waiting for jobs; retrying: {e}")
            time.sleep(1)
            continue

        if result is None:
            continue

        _,raw_load=result
        job = json.loads(raw_load)
        redis_client.set(f"status:{job['job_id']}","processing",ex=3600)
    
        try:
            process_image(job["job_id"],job["object_key"])
        except Exception as e:
            redis_client.set(f"status:{job["job_id"]}","Failed",ex=3600)
            print(f"[{job.get('job_id')}] FAILED: {e}")

if __name__ == "__main__":
    run_worker()