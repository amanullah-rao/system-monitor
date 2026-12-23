# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Amanullah

"""The Load history window: when the PC was under heavy load, one day at a time."""

from datetime import date, datetime, timedelta

from PySide6.QtCore import QLocale, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

import dialogs
import i18n
import styles
import theme
from formatting import format_duration
from i18n import N_, tr
from load_history import KEEP_DAYS, KINDS, LoadPeriod, LoadRecorder
from settings_dialog import usable_height
from styles import StyledButton, StyledFrame
from theme import match_title_bar

KIND_NAMES = {"cpu": N_("Processor"), "ram": N_("Memory"), "gpu": N_("Graphics")}
KIND_COLORS = {"cpu": "ACCENT", "ram": "GREEN", "gpu": "AMBER"}
DAY_SECONDS = 24 * 3600


def format_length(seconds: float) -> str:
    """A duration that also shows seconds when it's short."""
    if seconds < 60:
        return tr("{s}s").format(s=max(1, round(seconds)))
    return format_duration(seconds)


def clock(moment: float) -> str:
    return datetime.fromtimestamp(moment).strftime("%H:%M")


def day_text(day: date) -> str:
    if day == date.today():
        return tr("Today")
    if day == date.today() - timedelta(days=1):
        return tr("Yesterday")
    if i18n.current_language() == "ko":
        return QLocale("ko_KR").toString(day, "yyyy년 M월 d일 dddd")
    return QLocale("en_US").toString(day, "dddd, d MMMM yyyy")


class DayTimeline(QWidget):
    """The 24 hours of a day, one line per reading, with heavy load filled in."""

    LINE = 30
    BAR = 14
    LABEL_WIDTH = 92
    TOTAL_WIDTH = 72
    AXIS = 18

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._periods: list[LoadPeriod] = []
        self.setMouseTracking(True)
        self.setFixedHeight(self.LINE * len(KINDS) + self.AXIS)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_periods(self, periods: list[LoadPeriod]) -> None:
        self._periods = periods
        self.update()

    def _track(self) -> tuple[float, float]:
        return self.LABEL_WIDTH, max(1.0, self.width() - self.LABEL_WIDTH - self.TOTAL_WIDTH)

    def _block(self, period: LoadPeriod) -> QRectF:
        left, width = self._track()
        start = datetime.fromtimestamp(period.start)
        into_day = start.hour * 3600 + start.minute * 60 + start.second
        x = left + width * into_day / DAY_SECONDS
        # Short periods stay wide enough to see and point at.
        length = max(3.0, width * period.seconds / DAY_SECONDS)
        x = min(x, left + width - length)
        y = KINDS.index(period.kind) * self.LINE + (self.LINE - self.BAR) / 2
        return QRectF(x, y, length, self.BAR)

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, width = self._track()
        middle = Qt.AlignmentFlag.AlignVCenter
        font = QFont(self.font())
        font.setPixelSize(12)
        painter.setFont(font)
        for index, kind in enumerate(KINDS):
            top = index * self.LINE
            painter.setPen(QColor(theme.TEXT))
            painter.drawText(
                QRectF(0, top, self.LABEL_WIDTH - 8, self.LINE),
                Qt.AlignmentFlag.AlignLeft | middle, tr(KIND_NAMES[kind]),
            )
            total = sum(p.seconds for p in self._periods if p.kind == kind)
            painter.setPen(QColor(theme.TEXT if total else theme.MUTED))
            painter.drawText(
                QRectF(left + width + 8, top, self.TOTAL_WIDTH - 8, self.LINE),
                Qt.AlignmentFlag.AlignRight | middle,
                format_length(total) if total else "—",
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.TRACK))
            painter.drawRoundedRect(
                QRectF(left, top + (self.LINE - self.BAR) / 2, width, self.BAR), 4, 4
            )
        for period in self._periods:
            painter.setBrush(QColor(getattr(theme, KIND_COLORS[period.kind])))
            block = self._block(period)
            radius = min(3.0, block.width() / 2)
            painter.drawRoundedRect(block, radius, radius)
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(QColor(theme.MUTED))
        for hour in range(0, 25, 6):
            x = left + width * hour / 24
            area = QRectF(x - 20, self.LINE * len(KINDS), 40, self.AXIS)
            painter.drawText(area, Qt.AlignmentFlag.AlignHCenter | middle, f"{hour:02d}:00")

    def mouseMoveEvent(self, event) -> None:
        for period in reversed(self._periods):
            if self._block(period).adjusted(-2, -4, 2, 4).contains(event.position()):
                text = (
                    f"{tr(KIND_NAMES[period.kind])}  {clock(period.start)} – "
                    f"{clock(period.end)}  ·  {period.peak:.0f}%"
                )
                if period.app:
                    text += f"\n{period.app}"
                QToolTip.showText(event.globalPosition().toPoint(), text, self)
                return
        QToolTip.hideText()


class HistoryWindow(QDialog):
    REFRESH_MS = 5000

    def __init__(self, recorder: LoadRecorder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._recorder = recorder
        self._day = date.today()
        self.setWindowTitle(tr("Load history"))
        self.resize(760, min(620, usable_height(self)))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 18)
        outer.setSpacing(12)
        title = QLabel(tr("Load history"))
        title.setObjectName("appTitle")
        self._subtitle = QLabel()
        self._subtitle.setObjectName("muted")
        self._subtitle.setWordWrap(True)
        outer.addWidget(title)
        outer.addWidget(self._subtitle)

        days = QHBoxLayout()
        days.setSpacing(10)
        self._earlier = StyledButton("‹")
        self._earlier.setToolTip(tr("Previous day"))
        self._earlier.setAccessibleName(tr("Previous day"))
        self._earlier.clicked.connect(lambda: self._move(-1))
        self._later = StyledButton("›")
        self._later.setToolTip(tr("Next day"))
        self._later.setAccessibleName(tr("Next day"))
        self._later.clicked.connect(lambda: self._move(1))
        self._day_label = QLabel()
        self._day_label.setObjectName("bigValue")
        days.addWidget(self._earlier)
        days.addWidget(self._later)
        days.addWidget(self._day_label)
        days.addStretch(1)
        for button in (self._earlier, self._later):
            button.setAutoDefault(False)
        outer.addLayout(days)

        frame = StyledFrame("settingsGroup", "group")
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(16, 14, 16, 10)
        frame.apply_style()
        self._timeline = DayTimeline()
        inside.addWidget(self._timeline)
        outer.addWidget(frame)

        self._table = QTableWidget(0, 6)
        self._table.setHorizontalHeaderLabels(
            [tr("Time"), tr("Lasted"), tr("What"), tr("Peak"), tr("Average"), tr("Busiest app")]
        )
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(30)
        self._table.setShowGrid(False)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self._table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for column, width in enumerate((140, 90, 110, 80, 80)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            header.resizeSection(column, width)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self._empty = QLabel()
        self._empty.setObjectName("muted")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        outer.addWidget(self._table, 1)
        outer.addWidget(self._empty, 1)

        buttons = QHBoxLayout()
        self._clear = StyledButton(tr("Clear history…"))
        self._clear.setAutoDefault(False)
        self._clear.clicked.connect(self._clear_history)
        close = StyledButton(tr("Close"))
        close.setObjectName("primaryButton")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        buttons.addWidget(self._clear)
        buttons.addStretch(1)
        buttons.addWidget(close)
        outer.addLayout(buttons)

        self._timer = QTimer(self)
        self._timer.setInterval(self.REFRESH_MS)
        self._timer.timeout.connect(self.refresh)

    def show_day(self, day: date) -> None:
        self._day = day
        self.refresh()

    def _move(self, days: int) -> None:
        self.show_day(self._day + timedelta(days=days))

    def refresh(self) -> None:
        today = date.today()
        everything = self._recorder.periods()
        periods = [period for period in everything if period.day == self._day]
        self._day_label.setText(day_text(self._day))
        self._later.setEnabled(self._day < today)
        self._earlier.setEnabled(self._day > today - timedelta(days=KEEP_DAYS - 1))
        self._clear.setEnabled(bool(everything))
        text = tr(
            "Times when the processor, memory or graphics stayed at {percent}% or more. "
            "Recorded while System Monitor runs and kept on this PC for {days} days."
        ).format(percent=f"{self._recorder.level:.0f}", days=KEEP_DAYS)
        if not self._recorder.enabled:
            text = tr("Recording is turned off in Settings.")
        self._subtitle.setText(text)
        self._timeline.set_periods(periods)
        self._table.setVisible(bool(periods))
        self._empty.setVisible(not periods)
        self._empty.setText(tr("No heavy load was recorded on this day."))
        self._table.setRowCount(len(periods))
        for row, period in enumerate(periods):
            going_on = self._recorder.is_going_on(period)
            values = (
                f"{clock(period.start)} – {tr('now') if going_on else clock(period.end)}",
                format_length(period.seconds),
                tr(KIND_NAMES[period.kind]),
                f"{period.peak:.0f}%",
                f"{period.average:.0f}%",
                period.app or "—",
            )
            for column, value in enumerate(values):
                item = self._table.item(row, column)
                if item is None:
                    item = QTableWidgetItem()
                    self._table.setItem(row, column, item)
                item.setText(value)
                if column == 2:
                    item.setForeground(QColor(getattr(theme, KIND_COLORS[period.kind])))
                item.setToolTip(period.app if column == 5 else "")

    def _clear_history(self) -> None:
        if not dialogs.ask(
            self,
            tr("Clear history"),
            tr("Delete the load history of every day? This can't be undone."),
            tr("Delete"),
        ):
            return
        if not self._recorder.clear():
            dialogs.warn(
                self, tr("Clear history"), tr("Couldn't delete the history file. Try again.")
            )
        self.refresh()

    def apply_theme_colors(self) -> None:
        match_title_bar(self)
        self.refresh()
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        match_title_bar(self)
        self.show_day(date.today())
        self._timer.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def paintEvent(self, event) -> None:
        style = styles.current()
        if style.has_backdrop:
            painter = QPainter(self)
            style.paint_backdrop(painter, QRectF(self.rect()), self.devicePixelRatioF())
            painter.end()
        super().paintEvent(event)
