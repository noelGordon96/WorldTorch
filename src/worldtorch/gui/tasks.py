"""Running slow work (claiming takes about 20 seconds, copying longer, and a
play session lasts as long as the game) off the window's thread, so the
window keeps responding.

A BackgroundTask runs one function on its own QThread and hands the result,
or the exception, back to the window's thread through Qt signals. Lines the
work reports go through a LineReporter, which is safe to call from any thread.
"""

from PySide6.QtCore import QObject, QThread, Signal


class LineReporter(QObject):
    """A report(text) callable for the core (PlaySession's report=) that
    delivers each line to the window's thread."""

    line = Signal(str)

    def __call__(self, text):
        self.line.emit(str(text))


class BackgroundTask(QThread):
    """Runs function() on a worker thread. Connect succeeded(result) and
    failed(exception) before calling start(). Keep a reference to the task
    until it has finished (the window keeps them in a set)."""

    succeeded = Signal(object)
    failed = Signal(object)

    def __init__(self, function, parent=None):
        super().__init__(parent)
        self._function = function

    def run(self):
        try:
            result = self._function()
        except BaseException as error:  # noqa: BLE001 - every failure goes back to the window
            self.failed.emit(error)
            return
        self.succeeded.emit(result)


class TaskRunner(QObject):
    """Starts BackgroundTasks and keeps them alive until they finish."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = set()

    @property
    def busy(self):
        return bool(self._running)

    def run(self, function, on_success=None, on_failure=None):
        task = BackgroundTask(function, self)
        if on_success is not None:
            task.succeeded.connect(on_success)
        if on_failure is not None:
            task.failed.connect(on_failure)
        self._running.add(task)
        task.finished.connect(lambda: self._forget(task))
        task.start()
        return task

    def _forget(self, task):
        self._running.discard(task)
        task.deleteLater()

    def wait_for_all(self, milliseconds_each=5000):
        for task in list(self._running):
            task.wait(milliseconds_each)
