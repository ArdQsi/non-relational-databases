import os, random
from locust import HttpUser, task, between

# Реалистичное распределение размеров: много мелких, мало крупных
SIZES = [20_000] * 6 + [200_000] * 3 + [2_000_000]


class ArchiveUser(HttpUser):
    wait_time = between(0.1, 0.5)

    def on_start(self):
        self.uid = f"user{random.randint(1, 200)}"
        self.keys = []
        for _ in range(3):
            self._upload(track=False)

    def _upload(self, track=True):
        data = os.urandom(random.choice(SIZES))
        r = self.client.post("/files", data={"user_id": self.uid},
                             files={"file": ("photo.jpg", data, "image/jpeg")},
                             name="POST /files" if track else "POST /files [warmup]")
        if r.ok:
            self.keys.append(r.json()["key"])

    @task(10)
    def upload(self):
        self._upload()

    @task(60)
    def download(self):
        if self.keys:
            self.client.get(f"/files/{random.choice(self.keys)}", name="GET /files/{key}")

    @task(20)
    def listing(self):
        self.client.get("/list", params={"user_id": self.uid}, name="GET /list")

    @task(10)
    def presign(self):
        if self.keys:
            self.client.get(f"/presign/{random.choice(self.keys)}", name="GET /presign/{key}")
