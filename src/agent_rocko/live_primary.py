"""Serialize primary replacement against whole chat turns and jobs, including route selection."""
from contextlib import contextmanager
from functools import wraps
from threading import RLock, local


class PrimaryChanges:
    def __init__(self):
        self.lock = RLock()
        self.users = 0
        self.pending = None
        self._scope = local()

    @contextmanager
    def using(self):
        outer = getattr(self._scope, "held", False)
        with self.lock:
            self.users += 1
            self._scope.held = True
        try:
            yield
        finally:
            self.independent()
            self._scope.held = outer

    def independent(self):
        """Release this scope early once its route selection excludes the primary."""
        with self.lock:
            if getattr(self._scope, "held", False):
                self._scope.held = False
                self.users -= 1
                self._apply_if_idle()

    def resolved(self, worker, executor):
        route = getattr(executor, "route", None)
        if route is None:
            return
        if worker is None or (worker.route.provider_id, worker.route.endpoint_origin, worker.route.model) != (
                route.provider_id, route.endpoint_origin, route.model):
            self.independent()

    def schedule(self, apply):
        with self.lock:
            self.pending = apply
            self._apply_if_idle()

    def _apply_if_idle(self):
        if self.pending is not None and not self.users and self.pending():
            self.pending = None


def using_primary(method):
    """Hold the same admission boundary before resolving an executor and through its final receipt."""
    @wraps(method)
    def held(owner, *args, **kwargs):
        runtime = getattr(getattr(owner, "harness", None), "runtime", owner)
        changes = getattr(runtime, "primary_changes", None)
        if not isinstance(changes, PrimaryChanges):
            return method(owner, *args, **kwargs)
        with changes.using():
            if runtime is owner:
                changes.resolved(runtime.worker, kwargs.get("executor") or kwargs.get("model_executor"))
            return method(owner, *args, **kwargs)
    return held
