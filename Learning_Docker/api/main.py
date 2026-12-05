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
    endpoint_url=os.environ.get("MINIO_ENDPOINT"),
    aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID"),
    aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY"),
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
    redis_client.lpush("image_jobs",job_payload)

    return {"message":"Processing","job_id":job_id}
