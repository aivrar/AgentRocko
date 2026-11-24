"""One CPU finishing lane per speech pipeline; inference stays concurrent."""
from contextlib import contextmanager

from .runtime_limits import bounded_native_cpu_thread


class SpeechPostprocessingUnavailable(RuntimeError):
    """Already generated speech cannot be finished; do not regenerate it blindly."""


@contextmanager
def speech_postprocessing_scope(job_id, lock, cancelled):
    # The pipeline owns this lock, so completion cannot leave a global map or
    # semaphore behind. Health, cancellation and inference do not acquire it.
    acquired = False
    try:
        if lock is not None:
            while not acquired:
                if cancelled():
                    raise InterruptedError('Speech post-processing cancelled')
                acquired = lock.acquire(timeout=0.1)
        if cancelled():
            raise InterruptedError('Speech post-processing cancelled')
        try:
            with bounded_native_cpu_thread(cpu_millicores=1000, operation_id=job_id):
                yield
        except InterruptedError:
            raise
        except Exception as error:
            raise SpeechPostprocessingUnavailable(f'Speech audio finishing failed: {error}') from error
    finally:
        if acquired:
            lock.release()
