"""Keep Qt workers alive to finished and cancel only their owned processes."""
import subprocess
import threading
from PySide6.QtCore import QObject, Slot


def _stop_process(process):
    if process.poll() is not None:
        return
    try:
        import psutil
        for child in reversed(psutil.Process(process.pid).children(recursive=True)):
            try:
                child.terminate()
            except psutil.Error:
                pass
    except Exception:
        pass
    try:
        process.terminate()
    except OSError:
        pass


class OwnedProcesses:
    def __init__(self):
        self.processes = set()
        self.lock = threading.Lock()
        self.stopped = False

    def track(self, process):
        with self.lock:
            self.processes.add(process)
            stopped = self.stopped
        if stopped:
            _stop_process(process)
        return process

    def release(self, process):
        with self.lock:
            self.processes.discard(process)

    def terminate_process(self, process):
        """Stop a single tracked process (e.g., per-item timeout) without poisoning the whole batch."""
        _stop_process(process)
        self.release(process)

    def stop(self):
        with self.lock:
            self.stopped = True
            processes = tuple(self.processes)
        for process in processes:
            _stop_process(process)

    def wait(self):
        # Worker/shutdown only, never used by a normal-interaction GUI handler.
        with self.lock:
            processes = tuple(self.processes)
        for process in processes:
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            self.release(process)


class WorkerOwner(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.workers = set()
        self.closed = False

    def own(self, worker):
        if self.closed:
            raise RuntimeError('Worker owner already shut down')
        worker.setParent(self)
        self.workers.add(worker)
        worker.finished.connect(self._finished)
        worker.finished.connect(worker.deleteLater)

    @Slot()
    def _finished(self):
        try:
            self.workers.discard(self.sender())
        except RuntimeError:
            pass

    def shutdown(self):
        self.closed = True
        workers = tuple(self.workers)
        for worker in workers:
            try:
                if hasattr(worker, 'stop'):
                    worker.stop()
                else:
                    worker.requestInterruption()
            except RuntimeError:
                pass
        for worker in workers:
            try:
                if worker.isRunning():
                    worker.wait(5000)
                if worker.isRunning():
                    from PySide6.QtWidgets import QApplication
                    app = QApplication.instance()
                    # Detach parent (None, not app!) so ~QApplication never aborts on live QThread child
                    worker.setParent(None)
                    if app is not None:
                        bag = getattr(app, '_orphan_owned_workers', None)
                        if bag is None:
                            bag = set()
                            app._orphan_owned_workers = bag
                        bag.add(worker)
                        worker.finished.connect(lambda w=worker, b=bag: (b.discard(w), w.deleteLater()))
                        if not worker.isRunning():
                            bag.discard(worker)
                            worker.deleteLater()
                    else:
                        worker.finished.connect(worker.deleteLater)
                        if not worker.isRunning():
                            worker.deleteLater()
            except RuntimeError:
                pass
        self.workers.clear()


def editor_worker_owner():
    from PySide6.QtWidgets import QApplication
    application = QApplication.instance()
    owner = getattr(application, '_subtitle_worker_owner', None)
    if owner is None or owner.closed:
        owner = WorkerOwner(application)
        application._subtitle_worker_owner = owner
        application.aboutToQuit.connect(owner.shutdown)
    return owner
