"""Наполнение хранилища тестовыми данными: python scripts/seed.py 2000"""
import os, random, sys, requests

N = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
URL = os.getenv("API", "http://localhost:8000")
SIZES = [20_000] * 6 + [200_000] * 3 + [2_000_000]
s = requests.Session()
for i in range(N):
    uid = f"user{random.randint(1, 200)}"
    r = s.post(f"{URL}/files", data={"user_id": uid},
               files={"file": (f"img{i}.jpg", os.urandom(random.choice(SIZES)), "image/jpeg")})
    r.raise_for_status()
    if i % 100 == 0:
        print(i, r.json())
print("done")
