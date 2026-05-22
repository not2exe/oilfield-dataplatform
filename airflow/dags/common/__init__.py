# airflow/dags/common/__init__.py
import sys
from pathlib import Path

PROJECT_ROOT = Path("/opt/airflow/project")

for _path in (PROJECT_ROOT, PROJECT_ROOT / "etl"):
    _resolved = str(_path)
    if _resolved not in sys.path:
        sys.path.insert(0, _resolved)
