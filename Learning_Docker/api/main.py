import json
import logging
import os
import uuid
import boto3
import redis
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, File, HTTPException, UploadFile, status
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

app = FastAPI()

s3 = boto3.client(
    "s3",
    endpoint_url=os.environ["MINIO_URL"],
    aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID"),
    aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY"),
)

s3_public = boto3.client(
    "s3",
    endpoint_url=os.environ["MINIO_URL_PUBLIC"],
    aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID"),
    aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY"),
    config=boto3.session.Config(signature_version="s3v4"),
)

redis_client = redis.StrictRedis(host=os.environ.get("REDIS_HOST"), port=int(os.environ.get("REDIS_PORT",6379)), db=0,decode_responses=True)

BUCKET_NAME = "images"


@app.post("/upload",status_code=status.HTTP_201_CREATED)
def upload_image(file: UploadFile = File(...)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid file type. Only image files are allowed.")
    job_id=str(uuid.uuid4())
    object_key = f"raw/{job_id}_{file.filename}"

    s3.upload_fileobj(
        file.file,
        BUCKET_NAME,
        object_key,
        ExtraArgs={"ContentType":file.content_type}
    )

    job_payload = json.dumps({"job_id":job_id,"object_key":object_key})
    redis_client.set(f"status:{job_id}","queued",ex=3600)
    redis_client.lpush("image_jobs",job_payload)

    return {"message":"Processing","job_id":job_id}

@app.get("/images/{job_id}")
def get_processed_image(job_id:str):
    processed_key = f"processed/{job_id}.jpg"

    try:
        job_status = redis_client.get(f"status:{job_id}")
    except redis.exceptions.RedisError as e:
        logger.exception("Could not read processing status for job %s", job_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to check image status.",
        ) from e

    if job_status in ("queued", "processing"):
        raise HTTPException(
            status_code=status.HTTP_202_ACCEPTED,
            detail="Image is still being processed.",
        )
    if isinstance(job_status, str) and job_status.lower() == "failed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image processing failed.",
        )

    try:
        s3.head_object(Bucket=BUCKET_NAME, Key=processed_key)
    except ClientError as e:
        error = e.response.get("Error", {})
        code = str(error.get("Code", ""))
        http_status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in ("NoSuchKey", "NoSuchObject", "404", "NotFound") or http_status == 404:
            if job_status == "completed":
                logger.error(
                    "Job %s is marked completed but processed object %s is missing",
                    job_id,
                    processed_key,
                )
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Processed image is missing.",
                ) from e
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Image not found.",
            ) from e

        logger.exception(
            "MinIO error checking processed image for job %s (code=%s)",
            job_id,
            code,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error checking image status.",
        ) from e
    except BotoCoreError as e:
        logger.exception("MinIO is unavailable while checking job %s", job_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Image storage is unavailable.",
        ) from e

    url = s3_public.generate_presigned_url(
        ClientMethod="get_object",
        Params={"Bucket": BUCKET_NAME, "Key": processed_key},
        ExpiresIn=3600,
    )
    return {"url": url}