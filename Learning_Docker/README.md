# Learning Docker

Upload a photo and get back a grayscale JPEG. This Docker Compose project shows how FastAPI can accept a request immediately while a separate Python worker processes the image. Redis holds the jobs, MinIO stores the files, and Nginx routes requests to the API and the finished images.

## Run locally

You need Git and a running Docker installation with the Compose plugin. The stack uses host ports 80, 8080, and 9001.

1. Clone the repository and enter the folder containing `compose.yml`.

   ```sh
   git clone https://github.com/shashwatjaiswal2025-blip/Learning_Docker.git
   cd Learning_Docker/Learning_Docker
   ```

2. Create a file named `.env` next to `compose.yml`. Set your own MinIO username and password, using this format.

   ```dotenv
   MINIO_ROOT_USER=localminio
   MINIO_ROOT_PASSWORD=replace-with-your-own-password
   ```

3. Build and start the services.

   ```sh
   docker compose up -d --build
   docker compose ps -a
   ```

   The `minio-init` service creates the `images` bucket before the API and worker start. An exit code of 0 for this service means setup succeeded.

Open [the interactive API docs](http://localhost/docs) to try the endpoints in a browser. To inspect stored images, sign in to [the MinIO Console](http://localhost:9001) with the credentials from `.env`.

## Try an upload

From a terminal, submit a JPEG as the multipart field `file`. Replace `./photo.jpg` with the path to your photo.

```sh
curl -i -F 'file=@./photo.jpg;type=image/jpeg' http://localhost/upload
```

The API returns `201 Created` with a job ID like this one.

```json
{"message":"Processing","job_id":"550e8400-e29b-41d4-a716-446655440000"}
```

Use the job ID from your response in the next request.

```sh
job_id=550e8400-e29b-41d4-a716-446655440000
curl -i "http://localhost/images/$job_id"
```

| Response from `GET /images/{job_id}` | What to do |
| --- | --- |
| `202 Accepted` | The job is queued or processing. Repeat the request in a moment. |
| `200 OK` | Open the returned `url` to view or save the grayscale JPEG. |
| `400 Bad Request` | Processing failed. Check `docker compose logs worker` for the error. |
| `404 Not Found` | Check that you copied the job ID correctly. |

The download URL goes through Nginx at `http://localhost:8080` and is valid for one hour. Request the same job ID again to get a fresh URL for a stored image.

## Follow an image through the stack

1. **Upload.** Nginx forwards the request on port 80 to FastAPI. The API saves the original under `raw/` in the MinIO `images` bucket and pushes the job onto the Redis list `image_jobs`. [API source](api/main.py)
2. **Process.** The worker takes the next job, downloads the original, and uses Pillow to fit it within 800 × 800 pixels while preserving its aspect ratio. It converts the image to grayscale and saves it as `processed/<job_id>.jpg` in the same bucket. [Worker source](worker/worker.py)
3. **Retrieve.** The API checks MinIO for the finished file and returns a presigned URL when it is ready. Opening that URL sends the download request through Nginx to MinIO. [Nginx configuration](nginx/nginx.conf)

## Stop the stack

Run `docker compose down` from this directory to stop and remove the containers. MinIO keeps the bucket, originals, and processed images in the `minio_data` named volume for the next run. [Compose configuration](compose.yml)
