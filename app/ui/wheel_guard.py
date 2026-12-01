"""Prevent accidental mouse-wheel value changes on ComboBoxes, Sliders, and SpinBoxes."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QScrollBar,
    QWidget,
)

_GUARDED_TYPES = (QComboBox, QAbstractSlider, QAbstractSpinBox)
_FILTER_ATTR = "_botube_wheel_guard_filter"


def _is_guarded_control(obj: object) -> bool:
    if not isinstance(obj, _GUARDED_TYPES):
        return False
    if isinstance(obj, QScrollBar):
        return False
    return True


class WheelGuardFilter(QObject):
    """Event filter that ignores passive wheel events on form controls and forwards scroll cleanly."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._forwarding = False

    def _protect_widget(self, widget: QWidget) -> None:
        if widget is None:
            return
        if _is_guarded_control(widget):
            if widget.focusPolicy() == Qt.FocusPolicy.WheelFocus:
                widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            if not widget.property("_botube_wheel_guarded"):
                widget.setProperty("_botube_wheel_guarded", True)
                widget.installEventFilter(self)
        elif isinstance(widget, QWidget):
            if not widget.property("_botube_wheel_container"):
                widget.setProperty("_botube_wheel_container", True)
                widget.installEventFilter(self)

    def protect_tree(self, root: QWidget) -> None:
        if root is None:
            return
        self._protect_widget(root)
        for child in root.findChildren(QWidget):
            self._protect_widget(child)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        etype = event.type()
        if etype == QEvent.Type.Wheel and _is_guarded_control(obj):
            if bool(obj.property("_allow_wheel")):
                return False
            # Never hijack scroll wheels when hovering closed combos, sliders, or spinboxes.
            event.ignore()
            if not self._forwarding and isinstance(obj, QWidget):
                parent = obj.parentWidget()
                while parent is not None and not isinstance(parent, QAbstractScrollArea):
                    parent = parent.parentWidget()
                if parent is not None and parent.viewport() is not None:
                    self._forwarding = True
                    try:
                        QApplication.sendEvent(parent.viewport(), event)
                    finally:
                        self._forwarding = False
            return True
        if etype == QEvent.Type.ChildAdded:
            child = event.child() if hasattr(event, "child") else None
            if isinstance(child, QWidget):
                self.protect_tree(child)
        return False


def install_wheel_guard(root: QWidget | None) -> WheelGuardFilter | None:
    """Install recursive mouse-wheel protection on `root` and all current/future descendant controls."""
    if root is None:
        return None
    existing = getattr(root, _FILTER_ATTR, None)
    if isinstance(existing, WheelGuardFilter):
        existing.protect_tree(root)
        return existing
    flt = WheelGuardFilter(root)
    setattr(root, _FILTER_ATTR, flt)
    flt.protect_tree(root)
    return flt
