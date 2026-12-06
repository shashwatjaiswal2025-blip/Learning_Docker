import json
import os
import uuid
import boto3
import redis
from fastapi import FastAPI, File, HTTPException, UploadFile, status
from dotenv import load_dotenv

load_dotenv()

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
        image = s3.head_object(Bucket=BUCKET_NAME, Key=processed_key)
    except s3.exceptions.ClientError as e:
        code = e.response['Error']['Code']
        if code == 'NoSuchKey'or code == '404':
            job_status = redis_client.get(f"status:{job_id}")
            if job_status in ["queued","processing"]:
                raise HTTPException(status_code=status.HTTP_202_ACCEPTED, detail="Image is still being processed.")
            if job_status == "Failed":
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Image processing failed")

            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found.")
            
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Error checking image status.")

    url = s3_public.generate_presigned_url(
        ClientMethod="get_object",
        Params={"Bucket": BUCKET_NAME, "Key": processed_key},
        ExpiresIn=3600,
    )
    return {"url": url}