"""Set the workspace before importing any of Milo's workspace-bound modules."""

import os
import sys
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox


def main():
    app = QApplication(sys.argv)
    app.setOrganizationName("MiloAssistant")
    app.setApplicationName("Milo")
    prefs = QSettings()
    saved = prefs.value("workspace", "")
    if saved and not os.getenv("MILO_WORKSPACE"):
        if not Path(saved).is_dir():
            QMessageBox.warning(
                None,
                "Workspace unavailable",
                "Select an existing workspace in Settings. Opening Milo's launch directory.",
            )
            prefs.remove("workspace")
        else:
            os.environ["MILO_WORKSPACE"] = saved
    scripts = str(Path(sys.executable).parent)
    os.environ["PATH"] = scripts + os.pathsep + os.environ.get("PATH", "")
    try:
        from milo.desktop.window import Window

        window = Window(prefs)
    except Exception as exc:  # noqa: BLE001 - pythonw has no terminal for startup errors
        QMessageBox.critical(
            None,
            "Milo could not start",
            f"{type(exc).__name__}. Check the workspace and install requirements-desktop.txt.",
        )
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
