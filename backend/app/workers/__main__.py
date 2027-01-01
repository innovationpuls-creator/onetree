import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlmodel import Session

from app.database import get_engine
from app.services.worker_health_service import instance_is_healthy
from app.workers.knowledge_base_worker import run_worker

# A new container must publish its own heartbeat before smoke can proceed.
identity = Path(os.getenv("ONETREE_WORKER_ID_FILE", "/tmp/onetree-worker.id"))
if sys.argv[1:] == ["--healthcheck"]:
    with Session(get_engine()) as session:
        healthy = identity.is_file() and instance_is_healthy(
            session, identity.read_text(), datetime.now(timezone.utc)
        )
        raise SystemExit(0 if healthy else 1)
worker_id = f"worker-{uuid.uuid4().hex}"
if os.getenv("ONETREE_WORKER_ID_FILE"):
    identity.write_text(worker_id)
run_worker(poll_seconds=2.0, worker_id=worker_id)
