# superset/init/export_dashboard.py
import os

import requests

BASE = os.getenv("SUPERSET_BASE", "http://localhost:8088")
ADMIN = os.getenv("SUPERSET_ADMIN", "admin")
ADMIN_PW = os.getenv("SUPERSET_ADMIN_PASSWORD", "admin")
DASHBOARD_SLUG = os.getenv("DASHBOARD_SLUG", "forecast")
OUT_PATH = os.getenv("EXPORT_PATH", f"/app/superset_home/{DASHBOARD_SLUG}.zip")


def main():
    s = requests.Session()
    token = s.post(
        f"{BASE}/api/v1/security/login",
        json={"username": ADMIN, "password": ADMIN_PW, "provider": "db", "refresh": True},
    ).json()["access_token"]
    s.headers["Authorization"] = f"Bearer {token}"

    dashboards = s.get(f"{BASE}/api/v1/dashboard/?q=(page_size:100)").json()["result"]
    target = next(d for d in dashboards if d.get("slug") == DASHBOARD_SLUG)
    content = s.get(f"{BASE}/api/v1/dashboard/export/?q=!({target['id']})").content
    with open(OUT_PATH, "wb") as fh:
        fh.write(content)
    print(f"exported dashboard '{DASHBOARD_SLUG}' (id {target['id']}) -> {OUT_PATH} ({len(content)} bytes)")


if __name__ == "__main__":
    main()
