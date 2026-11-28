"""ФотоАрхив: тонкий API поверх MinIO (S3) с метриками Prometheus"""
import os, time, uuid, logging
from contextlib import contextmanager, asynccontextmanager
from datetime import datetime, timedelta

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import StreamingResponse, Response
from minio import Minio
from minio.error import S3Error
from minio.commonconfig import Filter, ENABLED
from minio.lifecycleconfig import LifecycleConfig, Rule, Expiration
from prometheus_client import (Counter, Histogram, CollectorRegistry, multiprocess,
                               generate_latest, CONTENT_TYPE_LATEST)

log = logging.getLogger("archive")
BUCKET = os.getenv("BUCKET", "archive")
client = Minio(
    os.getenv("MINIO_ENDPOINT", "minio:9000"),
    access_key=os.getenv("MINIO_ACCESS_KEY"),
    secret_key=os.getenv("MINIO_SECRET_KEY"),
    secure=False,
)

LAT = Histogram("archive_request_seconds", "Latency операций с хранилищем", ["op"],
                buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10))
ERR = Counter("archive_errors_total", "Ошибки операций", ["op"])
BYTES = Counter("archive_bytes_total", "Переданные байты", ["direction"])  # in / out


@contextmanager
def track(op: str):
    t = time.perf_counter()
    try:
        yield
    except Exception:
        ERR.labels(op).inc()
        raise
    finally:
        LAT.labels(op).observe(time.perf_counter() - t)


@asynccontextmanager
async def lifespan(_: FastAPI):
    for attempt in range(30):  # MinIO может стартовать дольше приложения
        try:
            if not client.bucket_exists(BUCKET):
                client.make_bucket(BUCKET)
            client.set_bucket_lifecycle(BUCKET, LifecycleConfig([
                Rule(ENABLED, rule_filter=Filter(prefix="tmp/"),
                     rule_id="expire-tmp", expiration=Expiration(days=1))]))
            break
        except Exception as e:
            log.warning("MinIO not ready (%s): %s", attempt, e)
            time.sleep(1)
    yield


app = FastAPI(title="PhotoArchive", lifespan=lifespan)


@app.get("/metrics")
def metrics():
    # несколько воркеров uvicorn -> метрики надо агрегировать между процессами
    reg = CollectorRegistry()
    multiprocess.MultiProcessCollector(reg)
    return Response(generate_latest(reg), media_type=CONTENT_TYPE_LATEST)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/files")
def upload(user_id: str = Form(...), file: UploadFile = File(...)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    now = datetime.utcnow()
    key = f"{user_id}/{now:%Y}/{now:%m}/{uuid.uuid4().hex}{ext}"
    f = file.file
    f.seek(0, 2); size = f.tell(); f.seek(0)
    with track("upload"):
        client.put_object(BUCKET, key, f, size,
                          content_type=file.content_type or "application/octet-stream",
                          metadata={"original-name": file.filename or "", "user-id": user_id})
    BYTES.labels("in").inc(size)
    return {"key": key, "size": size}


@app.get("/files/{key:path}")
def download(key: str):
    try:
        with track("download"):
            resp = client.get_object(BUCKET, key)
    except S3Error as e:
        if e.code == "NoSuchKey":
            raise HTTPException(404, "not found")
        raise HTTPException(502, e.code)

    def gen():
        try:
            for chunk in resp.stream(64 * 1024):
                BYTES.labels("out").inc(len(chunk))
                yield chunk
        finally:
            resp.close(); resp.release_conn()

    return StreamingResponse(gen(), media_type=resp.headers.get("Content-Type"))


@app.get("/list")
def list_files(user_id: str, limit: int = 50):
    with track("list"):
        out = []
        for obj in client.list_objects(BUCKET, prefix=f"{user_id}/", recursive=True):
            out.append({"key": obj.object_name, "size": obj.size})
            if len(out) >= limit:
                break
    return out


@app.get("/presign/{key:path}")
def presign(key: str):
    with track("presign"):
        url = client.presigned_get_object(BUCKET, key, expires=timedelta(minutes=15))
    return {"url": url}


@app.delete("/files/{key:path}")
def delete(key: str):
    with track("delete"):
        client.remove_object(BUCKET, key)
    return {"deleted": key}
