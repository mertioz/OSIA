#!/usr/bin/env python3
"""OSIA scheduled tasks (cron) — Bloc 5.

A small, dependency-free scheduler that runs task descriptions through the
agent on a recurring schedule, exactly as if the user had spoken them.

The job list lives in ``config/settings.json`` under ``cron_jobs`` as a list
of ``{"task": <description>, "schedule": <spec>, "enabled": <bool>,
"conversation_id": <id|null>}`` entries. ``schedule`` is one of:

  * ``"every <N> minutes"`` / ``"every <N> hours"`` / ``"every <N> days"``
  * ``"every <N> days at HH:MM"`` — every N calendar days at a wall-clock time
  * ``"at HH:MM"`` — fires once a day at that local wall-clock time
  * ``"once:YYYY-MM-DDTHH:MM"`` — fires exactly once at that local date+time,
    then the entry is auto-disabled (``enabled: false``) and persisted

The manager polls the settings on every tick, so jobs added / edited / toggled
in the Settings GUI take effect without restarting OSIA. A single background
daemon thread drives everything; :meth:`CronManager.start` and
:meth:`CronManager.stop` bracket its lifetime and shut it down cleanly.

This module is intentionally decoupled from the agent: the caller passes a
``run_task(description, conversation_id, scheduled_execution=...)`` callback
(see ``osia/main.py``) that actually executes the task and speaks the reply.
When a job is linked to a conversation, its id is passed through so the
callback can load that conversation's history and keep context across runs.
The structured execution context identifies the already-scheduled occurrence;
the manager otherwise only decides *when* to call it.

All log lines are prefixed ``[CRON]``.
"""

import hashlib
import inspect
import re
import sys
import threading
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Callable

from osia.config import CONFIG_DIR, get_setting, set_setting, settings_transaction
from osia.notifications import scheduled_notification_outcome

# How often the scheduler wakes to re-evaluate the job list. 20s keeps
# "at HH:MM" jobs accurate to within one tick while staying cheap.
DEFAULT_TICK_SECONDS = 20.0

_UNIT_SECONDS = {
    "minute": 60,
    "hour": 3600,
    "day": 86400,
}


def parse_run_window(value) -> tuple[time, time] | None:
    """Read an optional daily window expressed in the PC's wall-clock time."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"start", "end"}:
        raise ValueError("Run window requires a start and end in 24-hour HH:MM format.")
    start, end = value["start"], value["end"]
    for wall_time in (start, end):
        if not isinstance(wall_time, str) or not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", wall_time
        ):
            raise ValueError("Run window requires a start and end in 24-hour HH:MM format.")
    if start == end:
        raise ValueError("Run window start and end must be different.")
    return time.fromisoformat(start), time.fromisoformat(end)


def _run_window_is_open(value, now: datetime) -> bool:
    try:
        window = parse_run_window(value)
    except ValueError:
        return False
    if window is None:
        return True
    start, end = window
    local_time = now.time()
    if start < end:
        return start <= local_time < end
    return local_time >= start or local_time < end


def parse_schedule(spec: str) -> dict | None:
    """Parse a schedule string into a normalized descriptor.

    Returns one of::

        {"kind": "interval", "seconds": <int>}     # "every N minutes/hours/days"
        {"kind": "day_interval_at", "days": <int>, "hour": <int>, "minute": <int>}
        {"kind": "daily", "hour": <int>, "minute": <int>}   # "at HH:MM"
        {"kind": "once", "dt": <datetime>}    # "once:YYYY-MM-DDTHH:MM"

    or ``None`` when the spec is empty / unrecognised (the job is then skipped,
    not crashed).
    """
    if not isinstance(spec, str):
        return None
    s = spec.strip().lower()
    if not s:
        return None

    # "once:YYYY-MM-DDTHH:MM" — fire exactly once at this local date+time, then
    # auto-disable. The 'T' separator is lower-cased to 't' by ``.lower()`` above.
    m = re.match(r"^once:(\d{4})-(\d{2})-(\d{2})t([01]?\d|2[0-3]):([0-5]\d)$", s)
    if m:
        try:
            dt = datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3)),
                int(m.group(4)), int(m.group(5)),
            )
        except ValueError:
            return None  # impossible calendar date (e.g. 31/02)
        return {"kind": "once", "dt": dt}

    # "every <N> days at HH:MM" — calendar-day interval anchored to the
    # job's created_at / last_run_at metadata, but fired at a wall-clock time.
    m = re.match(
        r"^every\s+(\d+)\s*days?\s+at\s+([01]?\d|2[0-3]):([0-5]\d)$",
        s,
    )
    if m:
        n = int(m.group(1))
        if n <= 0:
            return None
        return {
            "kind": "day_interval_at",
            "days": n,
            "hour": int(m.group(2)),
            "minute": int(m.group(3)),
        }

    # "every <N> <unit>(s)"  — unit ∈ minute/hour/day (singular or plural).
    m = re.match(r"^every\s+(\d+)\s*(minute|hour|day)s?$", s)
    if m:
        n = int(m.group(1))
        if n <= 0:
            return None
        return {"kind": "interval", "seconds": n * _UNIT_SECONDS[m.group(2)]}

    # "at HH:MM" — daily wall-clock time (24h). Also accept a bare "HH:MM".
    m = re.match(r"^(?:at\s+)?([01]?\d|2[0-3]):([0-5]\d)$", s)
    if m:
        return {"kind": "daily", "hour": int(m.group(1)), "minute": int(m.group(2))}

    # "at H:MM am/pm" — daily 12-hour time (the GUI emits this when the user's
    # time_format is "12h"). Stored hour/minute stay 24h internally.
    m = re.match(r"^(?:at\s+)?(1[0-2]|0?[1-9]):([0-5]\d)\s*(am|pm)$", s)
    if m:
        hour = int(m.group(1)) % 12
        if m.group(3) == "pm":
            hour += 12
        return {"kind": "daily", "hour": hour, "minute": int(m.group(2))}

    return None


def _job_signature(job: dict) -> tuple:
    """Stable identity for a job slot, used to detect in-place edits."""
    model = job.get("model") if isinstance(job.get("model"), dict) else {}
    return (
        str(job.get("task", "")),
        str(job.get("schedule", "")),
        str(job.get("next_run_at", "")),
        str(job.get("timezone", "")),
        str(model.get("provider", "")),
        str(model.get("id", "")),
        int(job.get("task_revision", 0) or 0),
        str(job.get("definition_hash", "")),
        int(job.get("authorization_revision", 0) or 0),
        str(job.get("id", "")),
        job.get("run_window"),
    )


def _parse_job_datetime(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _job_anchor_date(job: dict, now: datetime):
    """Anchor day-interval schedules to last_run_at, then created_at, then now."""

    for key in ("last_run_at", "created_at"):
        dt = _parse_job_datetime(job.get(key))
        if dt is not None:
            return dt.date()
    return now.date()


def _scheduled_execution_context(
    *,
    task_id: str | None,
    schedule: str,
    conversation_id: str | None,
    scheduled_for: datetime,
    signature: tuple | None,
    original_request_id: str | None = None,
    authorization: dict | None = None,
) -> dict:
    """Return stable, body-free provenance for one scheduled occurrence."""

    stable_task_id = str(task_id or "").strip()
    if not stable_task_id:
        stable_task_id = "legacy_" + hashlib.sha256(
            repr(signature or ()).encode("utf-8")
        ).hexdigest()[:24]
    scheduled_marker = scheduled_for.isoformat(timespec="seconds")
    occurrence_id = "cron_occ_" + hashlib.sha256(
        f"{stable_task_id}\n{schedule}\n{scheduled_marker}".encode("utf-8")
    ).hexdigest()[:32]
    spec = parse_schedule(schedule) or {}
    kind = str(spec.get("kind") or "unknown")
    context = {
        "source": "scheduled_task",
        "task_id": stable_task_id,
        "occurrence_id": occurrence_id,
        "execution_id": occurrence_id,
        "conversation_id": conversation_id or None,
        "recurrence": {
            "schedule": schedule,
            "kind": kind,
            "recurring": kind != "once",
        },
    }
    if isinstance(authorization, dict):
        context.update({
            "task_revision": int(authorization.get("task_revision", 0) or 0),
            "definition_hash": str(authorization.get("definition_hash") or ""),
            "authorization_revision": int(
                authorization.get("authorization_revision", 0) or 0
            ),
            "policy_epoch": int(authorization.get("policy_epoch", 0) or 0),
            "execution_mode": str(authorization.get("execution_mode") or "agent"),
        })
    if original_request_id:
        context["original_request_id"] = str(original_request_id)
    return context


def _run_task_kwargs(
    callback: Callable[..., object],
    *,
    model: dict | None,
    scheduled_execution: dict,
) -> dict:
    """Select additive callback keywords without retrying callback bodies."""

    try:
        parameters = inspect.signature(callback).parameters
    except (TypeError, ValueError):
        return {
            "model": model,
            "scheduled_execution": scheduled_execution,
        }
    accepts_extra = any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )
    kwargs = {}
    if accepts_extra or "model" in parameters:
        kwargs["model"] = model
    if accepts_extra or "scheduled_execution" in parameters:
        kwargs["scheduled_execution"] = scheduled_execution
    return kwargs


class CronManager:
    """Background scheduler for OSIA's user-defined recurring tasks.

    Parameters
    ----------
    run_task:
        Callback invoked with the job's task description (and the linked
        conversation id, or ``None``) when a job fires. It runs on a dedicated
        worker thread so a slow task never stalls the scheduler. Exceptions
        raised by it are logged, never propagated.
    tick_seconds:
        Poll interval. Lower = more accurate "at HH:MM" firing, at a tiny
        CPU cost.
    """

    def __init__(
        self,
        run_task: Callable[..., object],
        tick_seconds: float = DEFAULT_TICK_SECONDS,
        notify_task: Callable[..., None] | None = None,
    ):
        self._run_task = run_task
        self._notify_task = notify_task
        self._tick = max(1.0, float(tick_seconds))
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock_handle = None
        # index -> {"sig": tuple, "last_run": datetime|None, "last_date": date|None}
        self._state: dict[int, dict] = {}
        # True while a fired task is still executing — prevents a long task
        # from overlapping with the next one it would otherwise trigger.
        self._busy = threading.Event()

    # ── Lifecycle ─────────────────────────────────────────────────────────

    def start(self) -> None:
        """Start the scheduler thread (idempotent)."""
        if self._thread and self._thread.is_alive():
            return
        if not self._acquire_owner_lock():
            print("[CRON] scheduler not started; another process owns cron")
            return
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(
            target=self._loop, name="osia-cron", daemon=True
        )
        self._thread.start()
        print("[CRON] scheduler started")

    def stop(self, timeout: float = 2.0) -> None:
        """Signal the scheduler to stop and wait briefly for it to exit."""
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=timeout)
        self._thread = None
        self._release_owner_lock()
        print("[CRON] scheduler stopped")

    def wake(self) -> None:
        """Wake the scheduler so settings changes are observed immediately."""

        self._wake.set()

    def _acquire_owner_lock(self) -> bool:
        if self._lock_handle is not None:
            return True
        lock_path = Path(CONFIG_DIR) / "cron.lock"
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(lock_path, "a+b")
            try:
                fh.seek(0)
                if not fh.read(1):
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
            except Exception:
                pass
            if sys.platform == "win32":
                import msvcrt

                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    fh.close()
                    return False
            else:
                import fcntl

                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    fh.close()
                    return False
            try:
                fh.seek(0)
                fh.truncate()
                fh.write(str(threading.get_ident()).encode("ascii", "ignore"))
                fh.flush()
            except Exception:
                pass
            self._lock_handle = fh
            return True
        except Exception as e:
            print(f"[CRON] owner lock unavailable: {e}")
            return False

    def _release_owner_lock(self) -> None:
        fh = self._lock_handle
        self._lock_handle = None
        if fh is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            fh.close()
        except Exception:
            pass

    # ── Main loop ─────────────────────────────────────────────────────────

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._check_jobs(datetime.now())
            except Exception as e:  # never let a bad job kill the scheduler
                print(f"[CRON] tick error: {e}")
            self._wake.wait(self._tick)
            self._wake.clear()

    def _check_jobs(self, now: datetime) -> None:
        try:
            from osia.scheduled_tasks import scheduler_jobs_snapshot

            jobs = scheduler_jobs_snapshot()
        except Exception:
            jobs = get_setting("cron_jobs", []) or []
        if not isinstance(jobs, list):
            return

        seen_indices = set()
        for idx, job in enumerate(jobs):
            if not isinstance(job, dict):
                continue
            seen_indices.add(idx)
            sig = _job_signature(job)
            st = self._state.get(idx)
            # A new slot, or one whose task/schedule was edited, starts fresh:
            # this means it won't immediately fire on startup or right after
            # an edit (it waits a full interval / the next scheduled time).
            if st is None or st["sig"] != sig:
                st = self._init_state(sig, job, now)
                self._state[idx] = st

            if not job.get("enabled", False):
                continue

            if not str(job.get("task", "")).strip():
                continue  # incomplete row — nothing to run

            spec = parse_schedule(job.get("schedule", ""))
            if spec is None:
                continue
            if not _run_window_is_open(job.get("run_window"), now):
                continue

            if self._is_due(spec, st, now):
                launched = self._fire(
                    job.get("task", ""), job.get("schedule", ""), st, now,
                    conversation_id=job.get("conversation_id"),
                    job_index=idx, signature=sig, task_id=job.get("id"),
                    title=job.get("title"), model=job.get("model"),
                    original_request_id=job.get("original_request_id"))
                # A one-shot job runs exactly once. Flag it in-memory as soon
                # as it launches; persistent disable/revocation happens in the
                # worker's terminal path so it cannot invalidate the authority
                # that the already-launched occurrence still needs.
                if launched and spec["kind"] == "once":
                    st["once_fired"] = True

        # Drop state for slots that no longer exist (jobs were removed).
        for stale in [i for i in self._state if i not in seen_indices]:
            del self._state[stale]

    @staticmethod
    def _init_state(sig: tuple, job: dict, now: datetime) -> dict:
        """Seed a job slot's timing so it doesn't fire immediately.

        Interval jobs anchor ``last_run`` at ``now`` (first fire one interval
        later). Daily jobs mark today as already-fired when ``now`` is already
        past today's scheduled time, so OSIA never "catches up" a missed run on
        startup.
        """
        st = {
            "sig": sig,
            "last_run": now,
            "last_date": None,
            "anchor_date": _job_anchor_date(job, now),
            "next_run": _parse_job_datetime(job.get("next_run_at")),
        }
        if st["next_run"] is not None:
            return st
        spec = parse_schedule(job.get("schedule", ""))
        if spec and spec["kind"] == "daily":
            scheduled = now.replace(
                hour=spec["hour"], minute=spec["minute"], second=0, microsecond=0
            )
            if now >= scheduled:
                st["last_date"] = now.date()
        elif spec and spec["kind"] == "day_interval_at":
            scheduled = now.replace(
                hour=spec["hour"], minute=spec["minute"], second=0, microsecond=0
            )
            days_since_anchor = (now.date() - st["anchor_date"]).days
            if (
                days_since_anchor >= 0
                and days_since_anchor % spec["days"] == 0
                and now >= scheduled
            ):
                st["last_date"] = now.date()
        return st

    @staticmethod
    def _is_due(spec: dict, st: dict, now: datetime) -> bool:
        if spec["kind"] == "once" and st.get("once_fired"):
            return False
        next_run = st.get("next_run")
        if next_run is not None:
            return now >= next_run
        if spec["kind"] == "interval":
            last = st.get("last_run")
            if last is None:
                return True
            return (now - last) >= timedelta(seconds=spec["seconds"])
        if spec["kind"] == "daily":
            if st.get("last_date") == now.date():
                return False
            scheduled = now.replace(
                hour=spec["hour"], minute=spec["minute"], second=0, microsecond=0
            )
            return now >= scheduled
        if spec["kind"] == "day_interval_at":
            pending = st.get("pending_due_date")
            if pending is not None and st.get("last_date") != pending:
                return True
            if st.get("last_date") == now.date():
                return False
            scheduled = now.replace(
                hour=spec["hour"], minute=spec["minute"], second=0, microsecond=0
            )
            if now < scheduled:
                return False
            anchor_date = st.get("anchor_date") or now.date()
            days_since_anchor = (now.date() - anchor_date).days
            if days_since_anchor < 0 or days_since_anchor % spec["days"] != 0:
                return False
            st["pending_due_date"] = now.date()
            return True
        if spec["kind"] == "once":
            # Fire once when the target time is reached (or already past, e.g.
            # OSIA started after it), then never again this session.
            return now >= spec["dt"]
        return False

    def _fire(self, task: str, schedule: str, st: dict, now: datetime,
              conversation_id: str | None = None, job_index: int | None = None,
              signature: tuple | None = None, task_id: str | None = None,
              title: str | None = None, model: dict | None = None,
              original_request_id: str | None = None) -> bool:
        """Launch a job's task on a worker thread.

        Returns ``True`` when the task was actually launched (timing state
        committed), ``False`` when it was skipped — empty task or the scheduler
        is busy with another run. Callers use this to know whether a one-shot
        job has run and may now be disabled.
        """
        task = (task or "").strip()
        if not task:
            return False
        try:
            from osia.scheduled_tasks import (
                preflight_scheduled_task,
                scheduled_occurrence_recorded,
            )

            preflight = preflight_scheduled_task(str(task_id or ""))
        except Exception:
            preflight = {
                "ok": False,
                "authorization_status": "authorization_required",
                "message": "authorization preflight unavailable",
            }
        if not preflight.get("ok"):
            blocked_status = str(
                preflight.get("authorization_status") or "authorization_required"
            )
            self._update_job_status(
                job_index, signature, task_id,
                last_status="blocked_authorization",
                last_error=blocked_status,
                authorization_status=blocked_status,
            )
            print(f"[CRON] authorization blocked before dispatch: {blocked_status}")
            return False
        current_job = preflight.get("job")
        run_window = None
        if isinstance(current_job, dict):
            if signature is not None and _job_signature(current_job) != signature:
                # The next tick will evaluate the edited job's own due time.
                return False
            task = str(current_job.get("task") or "").strip()
            schedule = str(current_job.get("schedule") or schedule)
            conversation_id = current_job.get("conversation_id") or None
            title = current_job.get("title") or title
            model = current_job.get("model") if isinstance(
                current_job.get("model"), dict
            ) else model
            original_request_id = (
                current_job.get("original_request_id") or original_request_id
            )
            run_window = current_job.get("run_window")
            if not _run_window_is_open(run_window, now):
                return False
        # If another scheduled task is still running, leave this job's timing
        # state UNTOUCHED so it stays "due" and retries on the next tick. We must
        # NOT mark it done here: a daily "at HH:MM" run blocked at its fire time
        # would otherwise be silently lost for the rest of the day.
        if self._busy.is_set():
            print(f"[CRON] busy — deferring '{task[:60]}' to the next tick")
            return False
        spec = parse_schedule(schedule)
        one_shot = bool(spec and spec["kind"] == "once")
        scheduled_for = st.get("next_run") or now
        execution_context = _scheduled_execution_context(
            task_id=task_id,
            schedule=schedule,
            conversation_id=conversation_id,
            scheduled_for=scheduled_for,
            signature=signature,
            original_request_id=original_request_id,
            authorization=current_job if isinstance(current_job, dict) else None,
        )
        if (
            one_shot and task_id and isinstance(current_job, dict)
            and scheduled_occurrence_recorded(execution_context, current_job)
        ):
            # A previous worker recorded this exact trigger, but could not
            # persist its disable. Retry only the disable after a restart.
            try:
                from osia.scheduled_tasks import disable_scheduled_task

                disable_scheduled_task(task_id, execution=execution_context)
            except Exception as e:
                print(f"[CRON] could not disable recorded one-shot: {type(e).__name__}")
            return False
        conversation_lease_claimed = False
        if conversation_id:
            try:
                from osia.conversations import claim_background_execution

                conversation_lease_claimed = claim_background_execution(
                    conversation_id,
                    execution_context["occurrence_id"],
                )
            except Exception:
                conversation_lease_claimed = False
            if not conversation_lease_claimed:
                print(
                    f"[CRON] conversation busy — deferring '{task[:60]}' "
                    "to the next tick"
                )
                return False
        def _release_lease() -> None:
            if conversation_lease_claimed:
                try:
                    from osia.conversations import release_background_execution

                    release_background_execution(
                        conversation_id,
                        execution_context["occurrence_id"],
                    )
                except Exception:
                    pass

        def _worker():
            start_gate.wait()
            if not launched:
                return
            try:
                try:
                    result = self._run_task(
                        task,
                        conversation_id,
                        **_run_task_kwargs(
                            self._run_task,
                            model=model,
                            scheduled_execution=execution_context,
                        ),
                    )
                    result = result if isinstance(result, dict) else {}
                    raw_status = str(result.get("status") or "").strip().lower()
                    status = scheduled_notification_outcome(raw_status)
                    job_status = "error" if status == "failed" else status
                    if raw_status == "completed":
                        job_status = "completed_unlinked" if result.get("conversation_stale") else "completed"
                    last_error = str(result.get("message") or "").strip()[:240]
                except Exception as e:
                    status = "failed"
                    job_status = "error"
                    last_error = str(e)[:240]
                    print(f"[CRON] task failed: {e}")
                finally:
                    _release_lease()
                try:
                    from osia.scheduled_tasks import (
                        record_scheduled_occurrence,
                        scheduled_execution_block_state,
                    )

                    blocked = scheduled_execution_block_state(execution_context)
                    occurrence_outcome = (
                        "cancelled_proven" if status == "user_cancelled"
                        else "blocked_execution" if (blocked and blocked != "user_cancelled") or status in {"hard_safety_block", "blocked_verified"}
                        else status if status in {"success_verified", "completed_unverified"}
                        else "outcome_unknown"
                    )
                    record_scheduled_occurrence(
                        execution_context,
                        outcome=occurrence_outcome,
                    )
                except Exception as e:
                    print(f"[CRON] could not record task outcome: {type(e).__name__}")
                try:
                    mark_scheduled_task_finished(execution_context)
                except Exception as e:
                    print(f"[CRON] could not settle task state: {type(e).__name__}")
                try:
                    update_scheduled_occurrence_status(
                        execution_context, last_status=job_status, last_error=last_error,
                    )
                except Exception as e:
                    print(f"[CRON] could not save final task status: {type(e).__name__}")
                try:
                    if one_shot and task_id:
                        from osia.scheduled_tasks import disable_scheduled_task

                        disable_scheduled_task(str(task_id), execution=execution_context)
                except Exception as e:
                    print(f"[CRON] could not disable completed one-shot: {e}")
                self._notify_completion(
                    task_id=task_id,
                    title=title or task[:80],
                    status=status,
                    conversation_id=conversation_id,
                )
            finally:
                self._busy.clear()

        self._busy.set()
        start_gate = threading.Event()
        admitted = False
        launched = False
        try:
            from osia.scheduled_tasks import (
                mark_scheduled_task_finished,
                mark_scheduled_task_running,
                update_scheduled_occurrence_status,
            )

            admitted = mark_scheduled_task_running(execution_context)
            if not admitted:
                self._update_job_status(
                    job_index, signature, task_id,
                    last_status="blocked_authorization",
                    last_error="authorization_stale",
                )
                return False
            next_run_at = self._next_run_after(
                schedule, now, scheduled_for=scheduled_for if run_window else None,
            )
            # Keep the original due time for a one-shot until it is disabled.
            # A failed final write must not re-arm the same occurrence in memory.
            timing = {} if one_shot else {"next_run_at": next_run_at, "next_run_schedule": schedule}
            # Ensure a worker exists before advancing the schedule. It cannot
            # dispatch until the occurrence and next due time are persisted.
            threading.Thread(
                target=_worker, name="osia-cron-task", daemon=True,
            ).start()
            if not update_scheduled_occurrence_status(
                execution_context,
                last_run_at=now.astimezone().isoformat(timespec="seconds"),
                last_status="running",
                last_occurrence_id=execution_context["occurrence_id"],
                **timing,
            ):
                return False
            print(f"[CRON] firing scheduled task ({schedule}): {task[:80]}")
            launched = True
            st.update(last_run=now, last_date=now.date(), anchor_date=now.date())
            st.pop("pending_due_date", None)
            if not one_shot:
                st["next_run"] = _parse_job_datetime(next_run_at)
            return True
        except Exception as e:
            print(f"[CRON] could not launch scheduled task: {type(e).__name__}")
            return False
        finally:
            if not launched:
                try:
                    _release_lease()
                    if admitted:
                        mark_scheduled_task_finished(execution_context)
                except Exception as e:
                    print(f"[CRON] could not settle task admission: {type(e).__name__}")
                finally:
                    self._busy.clear()
            start_gate.set()

    @staticmethod
    def _next_run_after(
        schedule: str, now: datetime, *, scheduled_for: datetime | None = None,
    ) -> str | None:
        try:
            from osia.scheduled_tasks import next_run_at_for_schedule

            spec = parse_schedule(schedule)
            if spec and spec.get("kind") == "once":
                return None
            if scheduled_for is not None and spec and spec["kind"] == "day_interval_at":
                # Deferring a launch past midnight must preserve its calendar cadence.
                period = timedelta(days=spec["days"])
                next_run = scheduled_for + (max(0, (now - scheduled_for) // period) + 1) * period
                return next_run.isoformat(timespec="minutes")
            return next_run_at_for_schedule(schedule, after=now)
        except Exception:
            return None

    def _notify_completion(
        self,
        *,
        task_id: str | None,
        title: str | None,
        status: str,
        conversation_id: str | None,
    ) -> None:
        callback = self._notify_task
        if callback is None:
            return
        try:
            callback(
                task_id=task_id,
                title=title,
                status=status,
                conversation_id=conversation_id,
            )
        except Exception as e:
            print(f"[CRON] notification callback failed: {e}")

    def _disable_once_job(
        self,
        idx: int,
        sig: tuple,
        task_id: str | None = None,
    ) -> None:
        """Persist ``enabled: false`` for the one-shot job at ``idx`` so it does
        not fire again after a restart. Matches on signature so a concurrent
        reorder/edit in the GUI never disables the wrong row."""
        try:
            jobs = get_setting("cron_jobs", []) or []
            if not isinstance(jobs, list) or not (0 <= idx < len(jobs)):
                return
            job = jobs[idx]
            if not isinstance(job, dict):
                return
            if task_id:
                matched = str(job.get("id") or "") == str(task_id)
            else:
                matched = _job_signature(job) == sig
            if not matched:
                return
            job["enabled"] = False
            job["next_run_at"] = None
            job["next_run_schedule"] = job.get("schedule")
            set_setting("cron_jobs", jobs)
            print(f"[CRON] one-shot complete — disabled: "
                  f"{str(job.get('task', ''))[:60]}")
        except Exception as e:
            print(f"[CRON] could not disable one-shot job: {e}")

    def _update_job_status(self, idx: int | None, sig: tuple | None,
                           task_id: str | None, **fields) -> None:
        """Best-effort metadata update for Settings/Mobile status displays."""

        try:
            with settings_transaction():
                jobs = get_setting("cron_jobs", []) or []
                if not isinstance(jobs, list):
                    return
                target = None
                if task_id:
                    for i, job in enumerate(jobs):
                        if isinstance(job, dict) and job.get("id") == task_id:
                            target = i
                            break
                elif idx is not None and 0 <= idx < len(jobs) and isinstance(jobs[idx], dict):
                    target = idx
                if target is None or (sig is not None and _job_signature(jobs[target]) != sig):
                    return
                jobs[target].update({k: v for k, v in fields.items() if v is not None})
                jobs[target]["updated_at"] = datetime.now().astimezone().isoformat(
                    timespec="seconds"
                )
                set_setting("cron_jobs", jobs)
        except Exception as e:
            print(f"[CRON] could not update job status: {e}")
