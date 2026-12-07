# Learning_Docker

## MinIO bucket

The `minio-init` service in `compose.yml` creates the `images` bucket automatically before the API and worker start. Set `MINIO_ROOT_USER` and `MINIO_ROOT_PASSWORD` in the project `.env` file, then run `docker compose up -d` from this directory.

MinIO data, including the bucket, persists in the `minio_data` volume.

Processed-image URLs are presigned through Nginx at `http://localhost:8080`. Compose publishes this port so the URLs returned by the API are reachable from the host. If the client downloading the image runs in another container on the Compose network, set `MINIO_URL_PUBLIC=http://nginx:8080` in `.env` so the returned URL uses the container-reachable Nginx hostname.