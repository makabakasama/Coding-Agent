"""Namespace-local pool heartbeat, independent of the job heartbeat transaction."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import logging

from repo_agent.infrastructure.file_io import now, read_json, write_json


log = logging.getLogger("repo_agent.worker")


def _path(queue):
    path = queue.store.root / "worker-monitor.json"
    if path.resolve() != path:
        raise ValueError("Invalid monitor path")
    return path


def _save(queue, value):
    try:
        write_json(_path(queue), value)
    except Exception:
        log.warning("Worker snapshot unavailable")


@contextmanager
def publisher(pool):
    # At most one outstanding heartbeat. Drain the writer before releasing the pool lock.
    try:
        writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pool-monitor")
    except Exception:
        log.warning("Worker snapshot writer unavailable")
        yield lambda status, active: None
        return
    pending = None

    def publish(status, active):
        nonlocal pending
        try:
            if status != "stopped" and pending is not None and not pending.done():
                return
            value = dict(namespace=pool.queue.namespace, worker=pool.worker_id, status=status,
                         capacity=pool.workers, active=active, at=now())
            pending = writer.submit(_save, pool.queue, value)
        except Exception:
            log.warning("Worker snapshot scheduling unavailable")

    try:
        yield publish
    finally:
        publish("stopped", 0)
        writer.shutdown()


def pool_state(queue):
    unknown = dict(status="unknown", capacity=None, active=None, updatedAt=None)
    try:
        data = read_json(_path(queue))
        if not isinstance(data, dict) or data.get("namespace") != queue.namespace:
            return unknown
        stamp = datetime.fromisoformat(data["at"].replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - stamp).total_seconds()
        capacity, active, status = data["capacity"], data["active"], data["status"]
        if (age < 0 or type(capacity) is not int or type(active) is not int
                or not 0 <= active <= capacity or capacity < 1
                or status not in ("online", "draining", "stopped")):
            return unknown
        unknown["updatedAt"] = stamp.isoformat()
        if status == "stopped" or age > 15:
            return dict(unknown, status="stopped" if status == "stopped" else "stale")
        return dict(unknown, status=status, capacity=capacity, active=active)
    except (OSError, ValueError, AttributeError, TypeError, KeyError, OverflowError, RecursionError):
        return unknown


def worker_monitor(queue):
    if queue is None:
        return {"enabled": False}
    # The bridge job ends when the coding task takes over. Count jobs by kind,
    # never add chat_turns.status to the dispatch count.
    with queue.store._connection() as conn:
        rows = conn.execute("""
            WITH jobs AS (
                SELECT 'task' AS kind, status, queued_at, heartbeat_at
                FROM task_dispatch WHERE namespace=%s AND status IN ('queued','running','unknown')
                UNION ALL
                SELECT job_kind, status, queued_at, heartbeat_at
                FROM chat_turn_jobs WHERE namespace=%s AND status IN ('queued','running','unknown')
            ), classified AS (
                SELECT kind, queued_at, CASE WHEN status='running' AND
                    (heartbeat_at IS NULL OR heartbeat_at < now()-interval '15 seconds')
                    THEN 'stale' ELSE status END AS state FROM jobs
            )
            SELECT kind, state, count(*), EXTRACT(EPOCH FROM now()-min(queued_at))
            FROM classified GROUP BY kind, state
        """, (queue.namespace, queue.namespace)).fetchall()
    jobs = {kind: dict(queued=0, running=0, stale=0, unknown=0, oldestWaitSeconds=None)
            for kind in ("task", "discuss", "execute_bridge")}
    for kind, state, count, age in rows:
        if kind in jobs and state in ("queued", "running", "stale", "unknown"):
            jobs[kind][state] = int(count)
            if state == "queued" and age is not None and age >= 0:
                jobs[kind]["oldestWaitSeconds"] = int(age)
    return dict(enabled=True, pool=pool_state(queue), jobs=jobs)
