"""One background job at a time. Only the GUI thread touches widgets."""

from dataclasses import dataclass, field
from threading import Event

from PySide6.QtCore import QThread, Signal

from milo.safety import Cancelled, approver, cancel_event, check_cancelled, review_all


@dataclass
class Decision:
    preview: str
    ready: Event = field(default_factory=Event)
    approved: bool = False

    def answer(self, approved):
        self.approved = approved
        self.ready.set()


class Job(QThread):
    progress = Signal(object)
    review = Signal(object)

    def __init__(self, operation, parent=None, *, strict=True):
        super().__init__(parent)
        self.strict = strict
        self.operation = operation
        self.stop = Event()
        self.result = None
        self.error = ""

    def ask(self, preview):
        decision = Decision(preview)
        self.review.emit(decision)
        while not decision.ready.wait(0.1):
            check_cancelled()
        return decision.approved and not self.stop.is_set()

    def run(self):
        # Context variables are thread-local. Never inherit CLI stdin approvals.
        consent = approver.set(self.ask)
        policy = review_all.set(self.strict)
        cancel = cancel_event.set(self.stop)
        try:
            check_cancelled()
            self.result = self.operation(self.progress.emit)
        except Cancelled:
            self.error = "Cancelled. Any completed actions remain in effect."
        except Exception as exc:  # noqa: BLE001 - keep raw provider details out of the UI
            self.error = f"{type(exc).__name__} · Could not complete this request. Check the workspace, inputs and configuration."
        finally:
            review_all.reset(policy)
            cancel_event.reset(cancel)
            approver.reset(consent)
