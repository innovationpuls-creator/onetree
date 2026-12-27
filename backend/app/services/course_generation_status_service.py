"""Per-chapter generation lease, held in memory by the gateway run that generates it.

The gateway renews the lease every 30 seconds while the run is alive. A run that
dies (gateway crash or redeploy) stops renewing, so the chapter frees itself after
``LEASE_TTL_SECONDS`` instead of staying locked. Renew, section writes, and release
must present the lease id handed out at start, so a stale run can never overwrite a
newer run's output or touch its lease.

Note: ``_RUNNING`` lives in single-process memory. Lease enforcement assumes a
single backend worker process; multi-worker or multi-replica deployments need a
database-backed lease.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, replace
from threading import Lock

# Four missed renewals (every 30s) before a silent run is considered gone.
LEASE_TTL_SECONDS = 120

BUSY_MESSAGE = (
    "这一章正在生成中，请等它完成后再试；如果生成意外中断，约 2 分钟后可以重新发起。"
)
LEASE_LOST_MESSAGE = "这一章的生成租约已失效或已被其他任务接管，本次写入已拒绝。"


class ChapterLeaseLostError(RuntimeError):
    """Raised when a run tries to persist chapter output without an active lease."""


@dataclass(frozen=True)
class CourseGenerationStatus:
    user_uid: str
    course_node_id: str
    chapter_section_id: str
    message: str
    lease_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    renewed_at: float = field(default_factory=time.monotonic)
    section_weaknesses: dict[str, dict[str, str]] = field(default_factory=dict)

    def expired(self, now: float) -> bool:
        return now - self.renewed_at >= LEASE_TTL_SECONDS


_LOCK = Lock()
_RUNNING: dict[tuple[str, str, str], CourseGenerationStatus] = {}


def _is_active_lease(
    running: CourseGenerationStatus | None, lease_id: str, now: float
) -> bool:
    return (
        bool(lease_id)
        and running is not None
        and running.lease_id == lease_id
        and not running.expired(now)
    )


def has_active_course_generation_lease(
    user_uid: str, course_node_id: str, chapter_section_id: str, lease_id: str
) -> bool:
    """True only when this exact lease exists and has not expired."""
    key = (user_uid, course_node_id, chapter_section_id)
    now = time.monotonic()
    with _LOCK:
        return _is_active_lease(_RUNNING.get(key), lease_id, now)


def assert_course_generation_lease(
    user_uid: str, course_node_id: str, chapter_section_id: str, lease_id: str
) -> CourseGenerationStatus:
    """Return the active matching lease; raise ``ChapterLeaseLostError`` otherwise."""
    key = (user_uid, course_node_id, chapter_section_id)
    with _LOCK:
        running = _RUNNING.get(key)
        if running is None or not _is_active_lease(running, lease_id, time.monotonic()):
            raise ChapterLeaseLostError(LEASE_LOST_MESSAGE)
        return running


def start_course_generation(
    user_uid: str,
    course_node_id: str,
    chapter_section_id: str,
    *,
    section_weaknesses: dict[str, dict[str, str]] | None = None,
) -> CourseGenerationStatus:
    """Take the chapter lease; raises ``ValueError`` while a live run holds it."""
    key = (user_uid, course_node_id, chapter_section_id)
    status = CourseGenerationStatus(
        user_uid=user_uid,
        course_node_id=course_node_id,
        chapter_section_id=chapter_section_id,
        message="AI 正在生成本章教学内容。",
        section_weaknesses=section_weaknesses or {},
    )
    with _LOCK:
        running = _RUNNING.get(key)
        if running is not None and not running.expired(time.monotonic()):
            raise ValueError(BUSY_MESSAGE)
        _RUNNING[key] = status
    return status


def renew_course_generation(
    user_uid: str, course_node_id: str, chapter_section_id: str, lease_id: str
) -> bool:
    """Keep this run's lease alive; ``False`` only when another live run holds it.

    A free chapter (no lease, or an expired one) is taken back under the same id:
    a backend restart forgets every lease, and that must not stop healthy runs.
    """
    key = (user_uid, course_node_id, chapter_section_id)
    now = time.monotonic()
    with _LOCK:
        running = _RUNNING.get(key)
        if running is not None and running.lease_id == lease_id and lease_id:
            _RUNNING[key] = replace(running, renewed_at=now)
            return True
        if running is not None and not running.expired(now):
            return False
        _RUNNING[key] = CourseGenerationStatus(
            user_uid=user_uid,
            course_node_id=course_node_id,
            chapter_section_id=chapter_section_id,
            message="AI 正在生成本章教学内容。",
            lease_id=lease_id,
            renewed_at=now,
        )
    return True


def finish_course_generation(
    user_uid: str, course_node_id: str, chapter_section_id: str, lease_id: str
) -> bool:
    """Release the lease if it is still active and this run's; ``False`` otherwise."""
    key = (user_uid, course_node_id, chapter_section_id)
    now = time.monotonic()
    with _LOCK:
        if not _is_active_lease(_RUNNING.get(key), lease_id, now):
            return False
        del _RUNNING[key]
    return True


def get_course_generation_status(
    user_uid: str, course_node_id: str, *, chapter_id: str | None = None
) -> CourseGenerationStatus | None:
    """Find a live course run, optionally scoped to one chapter."""
    now = time.monotonic()
    with _LOCK:
        for (running_user, running_course, chapter), status in _RUNNING.items():
            if (
                running_user == user_uid
                and running_course == course_node_id
                and (chapter_id is None or chapter == chapter_id)
                and not status.expired(now)
            ):
                return status
    return None
