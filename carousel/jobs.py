"""Registro de jobs em background (threads) com etapas, subtítulo e cancelamento.

Evolução de social/jobs.py; independente de app._tasks. O `target` recebe o
objeto `Job` e usa job.step / job.sub / job.warn / job.check_cancel.
"""
from __future__ import annotations

import copy
import threading
import time
import uuid

DEFAULT_STEPS = [
    ("ler", "Lendo o conteúdo"),
    ("preparar", "Preparando vídeo, áudio e fotos"),
    ("roteiro", "Criando o roteiro e os slides"),
    ("salvar", "Salvando o carrossel"),
    ("abrir", "Abrindo o editor"),
]

MAX_AGE = 3600  # segundos que um job terminado fica consultável

_jobs: dict[str, "Job"] = {}
_lock = threading.Lock()


class Cancelled(Exception):
    """Levantada por check_cancel() quando o cancelamento foi pedido."""


class Job:
    def __init__(self, kind, carousel_id=None):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind
        self.carousel_id = carousel_id
        self.status = "running"  # running | done | error | cancelled
        self.steps = [{"key": k, "label": l, "state": "pending"} for k, l in DEFAULT_STEPS]
        self._sub = None
        self.result = None
        self.error = None
        self.warnings: list[str] = []
        self.cancel_requested = False
        self.started = time.time()
        self.finished: float | None = None
        self._lock = threading.RLock()

    # ── API para o target ──────────────────────────────────────────────
    def set_steps(self, steps):
        """Substitui a lista de etapas (todas pendentes). steps = [(key, label), ...]."""
        with self._lock:
            self.steps = [{"key": k, "label": l, "state": "pending"} for k, l in steps]

    def step(self, key, label=None):
        """Ativa a etapa `key` e marca as anteriores como concluídas.
        Etapa desconhecida é acrescentada ao fim. Verifica cancelamento antes."""
        self.check_cancel()
        with self._lock:
            idx = next((i for i, s in enumerate(self.steps) if s["key"] == key), None)
            if idx is None:
                self.steps.append({"key": key, "label": label or key, "state": "pending"})
                idx = len(self.steps) - 1
            elif label:
                self.steps[idx]["label"] = label
            for i, s in enumerate(self.steps):
                if i < idx:
                    s["state"] = "done"
                elif i == idx:
                    s["state"] = "active"
                else:
                    s["state"] = "pending"
            self._sub = None

    def check_cancel(self):
        if self.cancel_requested:
            raise Cancelled()

    def sub(self, label, pct=None):
        with self._lock:
            self._sub = {"label": str(label), "pct": None if pct is None else float(pct)}

    def warn(self, msg):
        with self._lock:
            self.warnings.append(str(msg))

    # ── interno ────────────────────────────────────────────────────────
    def _finish(self, status, *, result=None, error=None):
        with self._lock:
            active = next((s for s in self.steps if s["state"] == "active"), None)
            if status == "done":
                for s in self.steps:
                    s["state"] = "done"
            elif active is not None:
                active["state"] = "error" if status == "error" else "cancelled"
            self.result = result
            self.error = error
            self.status = status
            self.finished = time.time()

    def snapshot(self):
        with self._lock:
            end = self.finished if self.finished is not None else time.time()
            return copy.deepcopy({
                "id": self.id,
                "kind": self.kind,
                "status": self.status,
                "steps": self.steps,
                "sub": self._sub,
                "elapsed": round(end - self.started, 2),
                "carousel_id": self.carousel_id,
                "error": self.error,
                "warnings": self.warnings,
                "result": self.result,
                "cancel_requested": self.cancel_requested,
            })


def _prune_locked(now=None):
    now = now or time.time()
    for jid in [jid for jid, j in _jobs.items()
                if j.finished is not None and now - j.finished > MAX_AGE]:
        _jobs.pop(jid, None)


def start(kind, target, *, carousel_id=None):
    """Roda target(job) numa thread daemon. Devolve o job_id."""
    job = Job(kind, carousel_id)
    with _lock:
        _prune_locked()
        _jobs[job.id] = job

    def run():
        try:
            res = target(job)
            if job.cancel_requested:
                job._finish("cancelled")  # resultado descartado
            else:
                job._finish("done", result=res)
        except Cancelled:
            job._finish("cancelled")
        except Exception as e:  # noqa: BLE001
            job._finish("error", error=str(e) or type(e).__name__)

    threading.Thread(target=run, daemon=True, name=f"carousel-job-{job.id}").start()
    return job.id


def get(job_id):
    with _lock:
        job = _jobs.get(job_id)
    return job.snapshot() if job else None


def cancel(job_id):
    """Pede o cancelamento. True se o job existia e ainda estava rodando."""
    with _lock:
        job = _jobs.get(job_id)
    if job is None:
        return False
    with job._lock:
        if job.status != "running":
            return False
        job.cancel_requested = True
    return True
