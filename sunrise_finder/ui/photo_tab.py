# -*- coding: utf-8 -*-
"""현장사진 EXIF/GPS 관리 탭."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QInputDialog,
    QMessageBox,
    QMenu,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..models import FieldSurveyState, PhotoRecord
from ..constants import PHOTO_EVIDENCE_TYPES
from ..services.activity_log import ActivityLog
from ..services.photo_metadata_service import PhotoMetadataService
from ..services.photo_workflow_service import PhotoWorkflowService
from ..services.task_coordinator import bind_qthread
from ..workers.photo_worker import PhotoImportWorker
from ..utils.paths import app_base_dir
from .layout_utils import apply_toolbar_spacing, style_mixed_button_group
from .styles import photo_page_stylesheet
from .workflow_components import WorkflowPageHeader, WorkflowNotice


PHOTO_UI_COLUMNS = ["파일명", "연결지점", "경도", "위도", "고도", "촬영방향", "경로지도", "공간지도", "상태", "증거유형"]


class PhotoFieldTab(QWidget):
    def __init__(
        self,
        shared_state: FieldSurveyState,
        changed_callback: Callable[[], None],
        focus_route_photo_callback: Callable[[str], None],
        focus_spatial_photo_callback: Callable[[str], None],
        activity_log: ActivityLog | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setProperty("uiPage", "photo")
        self.setStyleSheet(photo_page_stylesheet())
        self.shared_state = shared_state
        self.photo_worker: PhotoImportWorker | None = None
        self.changed_callback = changed_callback
        self.focus_route_photo_callback = focus_route_photo_callback
        self.focus_spatial_photo_callback = focus_spatial_photo_callback
        self.activity_log = activity_log or ActivityLog()
        self._updating = False

        self.table = QTableWidget(0, len(PHOTO_UI_COLUMNS))
        self.table.setHorizontalHeaderLabels(PHOTO_UI_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(27)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.itemSelectionChanged.connect(self._show_selected)
        self.table.itemChanged.connect(self._on_item_changed)

        self.preview = QLabel("사진을 선택하세요")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(300, 260)
        self.preview.setStyleSheet("background:#f3f7fb; border:1px solid #c9d8e6; border-radius:8px; color:#60758a;")
        self.preview.setScaledContents(False)
        self.metadata = QTextBrowser()
        self.metadata.setMinimumHeight(180)

        btn_files = QPushButton("사진 추가")
        btn_folder = QPushButton("폴더 추가")
        btn_map = QPushButton("지도 추가")
        btn_map.setToolTip("선택한 사진을 추가할 지도를 선택합니다.")
        btn_map.clicked.connect(self.choose_map_for_selected)
        btn_open = QPushButton("원본 열기")
        btn_tools = QPushButton("사진 보완")
        tools_menu = QMenu(btn_tools)
        tools_menu.addAction("촬영방향 설정", self.set_selected_direction)
        tools_menu.addAction("증거 유형 분류", self.set_selected_evidence_type)
        tools_menu.addAction("조사지점 연결", self.link_selected_to_point)
        tools_menu.addAction("가까운 지점 자동연결", self.auto_link_nearest_points)
        tools_menu.addSeparator()
        tools_menu.addAction("원본 사진 재연결", self.relink_missing_photos)
        btn_tools.setMenu(tools_menu)
        btn_delete = QPushButton("선택 삭제")
        btn_clear = QPushButton("전체 초기화")
        style_mixed_button_group((
            (btn_files, "primary"), (btn_folder, "project"),
            (btn_open, "neutral"), (btn_tools, "project"),
            (btn_map, "lookup"),
            (btn_delete, "danger"), (btn_clear, "danger"),
        ), width=104)
        btn_files.clicked.connect(self.add_files)
        btn_folder.clicked.connect(self.add_folder)
        btn_open.clicked.connect(self.open_selected)
        btn_delete.clicked.connect(self.delete_selected)
        btn_clear.clicked.connect(self.clear_all)

        # 공간분석 탭의 "분석 순서" 버튼행과 같은 구조로 한 줄에 정렬한다.
        # 가져오기 → 확인·보완 → 지도 반영 → 목록 관리 순서로 좌측부터 배치한다.
        toolbar_box = QGroupBox("사진 작업 순서")
        toolbar_box.setObjectName("panelBox")
        toolbar_box.setProperty("uiCard", "photoActions")
        toolbar = QHBoxLayout(toolbar_box)
        apply_toolbar_spacing(toolbar)
        for btn in (btn_files, btn_folder, btn_open, btn_tools, btn_map, btn_delete, btn_clear):
            toolbar.addWidget(btn)
        toolbar.addStretch(1)

        self.summary = QLabel("현장사진 0건 | GPS 확인 0건 | 위치정보 없음 0건")
        self.summary.setProperty("uiRole", "emptyHint")

        list_box = QGroupBox("현장사진 목록")
        list_box.setObjectName("panelBox")
        list_box.setProperty("uiCard", "photoList")
        list_layout = QVBoxLayout(list_box)
        list_layout.addWidget(self.table)

        detail_box = QGroupBox("사진 미리보기·메타데이터")
        detail_box.setObjectName("panelBox")
        detail_box.setProperty("uiCard", "photoDetail")
        detail_layout = QVBoxLayout(detail_box)
        detail_layout.addWidget(self.preview, 2)
        detail_layout.addWidget(self.metadata, 1)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(list_box)
        splitter.addWidget(detail_box)
        splitter.setSizes([820, 460])
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        self.page_header = WorkflowPageHeader("04", "현장사진", "사진의 GPS·촬영방향·지점 연결을 확인하고 지도와 프로젝트에 안전하게 반영합니다.", "사진 관리")
        layout.addWidget(self.page_header)
        layout.addWidget(WorkflowNotice("대량 사진은 백그라운드에서 판독됩니다. GPS가 없는 사진은 지점 연결 또는 좌표 보완 후 지도에 표시할 수 있습니다."))
        layout.addWidget(toolbar_box)
        layout.addWidget(self.summary)
        layout.addWidget(splitter, 1)
        self.refresh()

    def _selected_indices(self) -> list[int]:
        return sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})

    def _selected_photos(self) -> list[PhotoRecord]:
        return [
            self.shared_state.photos[row]
            for row in self._selected_indices()
            if 0 <= row < len(self.shared_state.photos)
        ]

    def _selected_photo(self) -> PhotoRecord | None:
        photos = self._selected_photos()
        return photos[0] if photos else None

    def _import_paths(self, paths: list[Path]) -> None:
        if not paths:
            return
        if self.photo_worker is not None and self.photo_worker.isRunning():
            QMessageBox.information(self, "사진 판독 진행 중", "현재 사진 판독이 끝난 뒤 다시 추가하세요.")
            return
        existing = {str(Path(p.file_path).resolve()).lower() for p in self.shared_state.photos if p.file_path}
        candidates = [p for p in paths if str(p.resolve()).lower() not in existing]
        if not candidates:
            QMessageBox.information(self, "추가할 사진 없음", "이미 추가된 사진이거나 지원되는 사진 파일을 찾지 못했습니다.")
            return
        self.summary.setText(f"현장사진 {len(candidates)}건 판독 준비 중…")
        self.photo_worker = PhotoImportWorker(candidates, parent=self, max_workers=4)
        self.photo_worker.progress.connect(
            lambda done, total, name: self.summary.setText(f"사진 판독 {done}/{total} | {name}")
        )
        self.photo_worker.finished_ok.connect(self._on_photo_import_finished)
        self.photo_worker.cancelled.connect(self._on_photo_import_finished)
        self.photo_worker.error.connect(self._on_photo_import_error)
        self.photo_worker.finished.connect(self._cleanup_photo_worker)
        bind_qthread(self.photo_worker, "photo_import", total=len(candidates))
        self.photo_worker.start()

    def _on_photo_import_finished(self, records, errors) -> None:
        records = list(records or [])
        errors = list(errors or [])
        # 신규 사진은 사용자가 [지도 추가]에서 대상을 선택하기 전까지
        # 어느 지도에도 자동 표시하지 않는다.
        for record in records:
            record.route_map_visible = False
            record.spatial_map_visible = False
        self.shared_state.photos.extend(records)
        if records:
            self.activity_log.add("현장사진 추가", f"{len(records)}건, GPS {sum(1 for p in records if p.has_gps())}건")
            self.changed_callback()
        self.refresh()
        if errors:
            QMessageBox.warning(self, "일부 사진 판독 실패", "\n".join(errors[:15]) + (f"\n외 {len(errors)-15}건" if len(errors) > 15 else ""))
        elif not records:
            QMessageBox.information(self, "추가할 사진 없음", "지원되는 사진 파일을 판독하지 못했습니다.")

    def _on_photo_import_error(self, detail: str) -> None:
        self.refresh()
        QMessageBox.critical(self, "사진 판독 오류", (detail or "알 수 없는 오류")[-1800:])

    def _cleanup_photo_worker(self) -> None:
        worker = self.photo_worker
        self.photo_worker = None
        if worker is not None:
            worker.deleteLater()

    def add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "현장사진 선택", str(app_base_dir()), "Images (*.jpg *.jpeg *.tif *.tiff *.webp *.png *.bmp)")
        self._import_paths([Path(p) for p in paths])

    def add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "현장사진 폴더 선택", str(app_base_dir()))
        if folder:
            self._import_paths(PhotoMetadataService.files_in_folder(folder))

    def set_selected_direction(self) -> None:
        """EXIF에 방향이 없거나 잘못된 경우 사용자가 촬영방향을 직접 보정한다.

        0°=북, 90°=동, 180°=남, 270°=서 기준이다. 빈 값 입력 시
        수동 방향을 지운다. 원본 사진 EXIF는 수정하지 않고 프로젝트 값만 변경한다.
        """
        photo = self._selected_photo()
        if photo is None:
            QMessageBox.information(self, "선택 필요", "촬영방향을 설정할 사진을 선택하세요.")
            return
        current = str(photo.direction_deg or "")
        value, ok = QInputDialog.getText(
            self,
            "촬영방향 설정",
            "촬영방향을 입력하세요.\n0°=북, 90°=동, 180°=남, 270°=서\n빈 값은 방향정보 삭제입니다.",
            text=current,
        )
        if not ok:
            return
        value = value.strip()
        if not value:
            photo.direction_deg = ""
        else:
            normalized = PhotoMetadataService.normalize_direction(value)
            if normalized is None:
                QMessageBox.warning(self, "입력 오류", "촬영방향은 0 이상 360 미만의 숫자로 입력하세요.")
                return
            photo.direction_deg = f"{normalized:.1f}"
        self.activity_log.add("사진 촬영방향 수정", f"{photo.file_name}: {photo.direction_deg or '삭제'}")
        self.changed_callback()
        self.refresh()

    def set_selected_evidence_type(self) -> None:
        photos = self._selected_photos()
        if not photos:
            QMessageBox.information(self, "선택 필요", "증거 유형을 지정할 사진을 선택하세요.")
            return
        current_types = {str(photo.evidence_type or "") for photo in photos}
        mixed_label = "선택 사진별 분류 유지"
        choices = ([mixed_label] if len(current_types) > 1 else []) + ["미분류", *PHOTO_EVIDENCE_TYPES]
        current = next(iter(current_types)) if len(current_types) == 1 else mixed_label
        selected, ok = QInputDialog.getItem(
            self, "사진 증거 유형 분류",
            f"선택한 {len(photos)}개 사진의 증거 유형을 지정하세요. 사진 내용은 담당자가 확인해야 합니다.",
            choices, choices.index(current) if current in choices else 0, False,
        )
        if not ok:
            return
        if selected == mixed_label:
            return
        evidence_type = "" if selected == "미분류" else str(selected)
        for photo in photos:
            photo.evidence_type = evidence_type
        label = evidence_type or "미분류"
        self.activity_log.add("사진 증거 유형 분류", f"{len(photos)}건 → {label} (담당자 확인)")
        self.changed_callback()
        self.refresh()

    def _linked_point_name(self, photo: PhotoRecord) -> str:
        for point in self.shared_state.points:
            if int(point.point_id) == int(photo.linked_point_id or 0):
                return point.name or f"지점 {point.point_id}"
        return ""

    def link_selected_to_point(self) -> None:
        rows = self._selected_indices()
        if not rows:
            QMessageBox.information(self, "선택 필요", "조사지점에 연결할 사진을 선택하세요.")
            return
        points = [p for p in self.shared_state.points if p.x and p.y]
        if not points:
            QMessageBox.warning(self, "조사지점 없음", "좌표가 있는 조사지점을 먼저 생성하세요.")
            return
        labels = [f"{p.name or f'지점 {p.point_id}'} | {p.address()}" for p in points]
        selected, ok = QInputDialog.getItem(self, "조사지점 연결", "사진과 연결할 조사지점을 선택하세요.", labels, 0, False)
        if not ok:
            return
        point = points[labels.index(selected)]
        changed = 0
        for row in rows:
            if 0 <= row < len(self.shared_state.photos):
                photo = self.shared_state.photos[row]
                PhotoWorkflowService.link_to_point(photo, point, use_point_location=not photo.has_gps())
                changed += 1
        self.activity_log.add("사진 조사지점 연결", f"{changed}건 → {point.name or point.point_id}")
        self.changed_callback()
        self.refresh()

    def auto_link_nearest_points(self) -> None:
        points = [p for p in self.shared_state.points if p.x and p.y]
        if not points:
            QMessageBox.warning(self, "조사지점 없음", "좌표가 있는 조사지점을 먼저 생성하세요.")
            return
        rows = self._selected_indices()
        photos = [self.shared_state.photos[i] for i in rows if 0 <= i < len(self.shared_state.photos)] if rows else list(self.shared_state.photos)
        threshold, ok = QInputDialog.getDouble(
            self, "가까운 지점 자동연결", "최대 연결거리(m)", 500.0, 1.0, 100000.0, 0
        )
        if not ok:
            return
        linked, details = PhotoWorkflowService.auto_link_nearest(photos, points, threshold)
        if linked:
            self.activity_log.add("사진 가까운 지점 연결", f"{linked}건, 최대 {threshold:.0f}m")
            self.changed_callback()
            self.refresh()
        preview = "\n".join(f"{name} → {point} ({distance:.1f}m)" for name, point, distance in details[:12])
        QMessageBox.information(
            self, "자동연결 결과", f"{linked}건을 가까운 조사지점과 연결했습니다." + (f"\n\n{preview}" if preview else "")
        )

    def relink_missing_photos(self) -> None:
        missing = [p for p in self.shared_state.photos if not Path(p.file_path).is_file()]
        if not missing:
            QMessageBox.information(self, "재연결 불필요", "현재 원본 경로가 끊긴 사진이 없습니다.")
            return
        folder = QFileDialog.getExistingDirectory(self, "원본 사진 재검색 폴더", str(app_base_dir()))
        if not folder:
            return
        result = PhotoWorkflowService.relink_missing(missing, folder)
        if result.relinked:
            self.activity_log.add("사진 원본 재연결", f"{result.relinked}건 / 검색 {result.scanned_files}건")
            self.changed_callback()
            self.refresh()
        engine = "C++ 가속" if result.native_acceleration else "Python 호환 경로"
        QMessageBox.information(
            self,
            "원본 재연결 결과",
            f"재연결 {result.relinked}건\n미해결 {result.unresolved}건\n검색 사진 {result.scanned_files}건\n처리 엔진: {engine}",
        )

    def delete_selected(self) -> None:
        rows = self._selected_indices()
        if not rows:
            QMessageBox.information(self, "선택 필요", "삭제할 사진을 선택하세요.")
            return
        if QMessageBox.question(self, "사진 목록 삭제", f"선택한 {len(rows)}건을 프로젝트 사진 목록에서 제거하시겠습니까?\n원본 파일은 삭제하지 않습니다.") != QMessageBox.Yes:
            return
        for row in reversed(rows):
            if 0 <= row < len(self.shared_state.photos):
                del self.shared_state.photos[row]
        self.changed_callback()
        self.refresh()

    def clear_all(self) -> None:
        if not self.shared_state.photos:
            return
        if QMessageBox.question(self, "현장사진 초기화", "프로젝트의 현장사진 목록을 모두 초기화하시겠습니까?\n원본 파일은 삭제하지 않습니다.") != QMessageBox.Yes:
            return
        self.shared_state.photos = []
        self.changed_callback()
        self.refresh()

    def _add_selected_to_map(self, target: str) -> None:
        photos = self._selected_photos()
        if not photos:
            QMessageBox.information(self, "선택 필요", "지도에 추가할 사진을 선택하세요.")
            return
        usable = [photo for photo in photos if photo.has_gps()]
        if not usable:
            QMessageBox.warning(self, "GPS 정보 없음", "선택한 사진에는 지도에 표시할 위도·경도 정보가 없습니다.")
            return
        if target == "spatial":
            for photo in usable:
                photo.route_map_visible = False
                photo.spatial_map_visible = True
            label = "공간분석 지도"
            focus_callback = self.focus_spatial_photo_callback
        else:
            for photo in usable:
                photo.route_map_visible = True
                photo.spatial_map_visible = False
            label = "경로설정 지도"
            focus_callback = self.focus_route_photo_callback
        self.activity_log.add("사진 지도 추가", f"{label} {len(usable)}건")
        self.changed_callback()
        self.refresh()
        focus_callback(usable[0].photo_id)
        skipped = len(photos) - len(usable)
        if skipped:
            QMessageBox.information(self, "일부 사진 제외", f"{label}에 {len(usable)}건을 추가했습니다.\nGPS가 없는 {skipped}건은 제외했습니다.")

    def choose_map_for_selected(self) -> None:
        """선택 사진을 표시할 지도를 명시적인 2버튼 대화상자에서 선택한다."""
        if not self._selected_photos():
            QMessageBox.information(self, "선택 필요", "지도에 추가할 사진을 먼저 선택하세요.")
            return

        box = QMessageBox(self)
        box.setWindowTitle("사진을 추가할 지도 선택")
        box.setIcon(QMessageBox.Question)
        box.setText("선택한 사진을 어느 지도에 추가하시겠습니까?")
        box.setInformativeText("사진은 선택한 지도에만 표시되며, 다른 지도에서는 자동으로 제거됩니다.")
        route_button = box.addButton("2. 지도·경로 설정", QMessageBox.AcceptRole)
        spatial_button = box.addButton("3. 공간분석", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(route_button)
        box.exec()

        clicked = box.clickedButton()
        if clicked is route_button:
            self.add_selected_to_route_map()
        elif clicked is spatial_button:
            self.add_selected_to_spatial_map()

    def add_selected_to_route_map(self) -> None:
        self._add_selected_to_map("route")

    def add_selected_to_spatial_map(self) -> None:
        self._add_selected_to_map("spatial")

    def open_selected(self) -> None:
        photo = self._selected_photo()
        if photo is None:
            QMessageBox.information(self, "선택 필요", "열 사진을 선택하세요.")
            return
        path = Path(photo.file_path)
        if not path.exists():
            QMessageBox.warning(self, "파일 없음", f"원본 사진을 찾을 수 없습니다.\n{path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating or item is None:
            return
        row = item.row()
        if not (0 <= row < len(self.shared_state.photos)):
            return
        photo = self.shared_state.photos[row]
        if item.column() == 6:
            photo.route_map_visible = item.checkState() == Qt.Checked
        elif item.column() == 7:
            photo.spatial_map_visible = item.checkState() == Qt.Checked
        else:
            return
        self.changed_callback()

    def select_photo_id(self, photo_id: str) -> None:
        ids = [part.strip() for part in str(photo_id or "").split(",") if part.strip()]
        if not ids:
            return
        wanted = ids[0]
        for row, photo in enumerate(self.shared_state.photos):
            if str(photo.photo_id) == wanted:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0), QAbstractItemView.PositionAtCenter)
                return

    def _show_selected(self) -> None:
        photo = self._selected_photo()
        if photo is None:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("사진을 선택하세요")
            self.metadata.clear()
            return
        reader = QImageReader(photo.file_path)
        reader.setAutoTransform(True)
        image = reader.read()
        pix = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
        if pix.isNull():
            self.preview.setPixmap(QPixmap())
            self.preview.setText("미리보기를 불러올 수 없습니다")
        else:
            self.preview.setText("")
            self.preview.setPixmap(pix.scaled(self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.metadata.setHtml(
            f"<h3>{photo.file_name}</h3>"
            f"<p><b>촬영시각</b> {photo.captured_at or '-'}<br>"
            f"<b>위치</b> {photo.latitude or '-'}, {photo.longitude or '-'}<br>"
            f"<b>고도</b> {photo.altitude_m or '-'} m &nbsp; <b>촬영방향</b> {photo.direction_deg or '-'}°<br>"
            f"<span style='color:#60758a'>방향값은 EXIF GPSImgDirection이 있으면 자동 판독하고, 없으면 [촬영방향 설정]에서 수동 입력할 수 있습니다.</span><br>"
            f"<b>카메라</b> {photo.camera_label() or '-'}<br>"
            f"<b>연결지점</b> {self._linked_point_name(photo) or '-'} &nbsp; <b>위치출처</b> {photo.location_source or '-'}<br>"
            f"<b>증거유형</b> {photo.evidence_type or '미분류'} (담당자 확인)<br>"
            f"<b>파일 지문</b> {(photo.fingerprint[:16] if photo.fingerprint else '-')} ({photo.fingerprint_engine or '-'})<br>"
            f"<b>크기</b> {photo.width_px} × {photo.height_px}px<br>"
            f"<b>상태</b> {photo.status}</p>"
        )

    def refresh(self) -> None:
        self._updating = True
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(0)
            for photo in self.shared_state.photos:
                row = self.table.rowCount()
                self.table.insertRow(row)
                values = [
                    photo.file_name, self._linked_point_name(photo),
                    photo.longitude, photo.latitude, photo.altitude_m, photo.direction_deg,
                    "", "", photo.status, photo.evidence_type or "미분류",
                ]
                for col, value in enumerate(values):
                    item = QTableWidgetItem(str(value or ""))
                    if col in (6, 7):
                        item.setFlags((item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
                        checked = photo.route_map_visible if col == 6 else photo.spatial_map_visible
                        item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                        item.setTextAlignment(Qt.AlignCenter)
                    else:
                        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                    self.table.setItem(row, col, item)
        finally:
            self._updating = False
            self.table.setUpdatesEnabled(True)
        widths = [180, 108, 92, 92, 60, 82, 76, 76, 104, 92]
        for idx, width in enumerate(widths):
            self.table.setColumnWidth(idx, width)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        gps_count = sum(1 for p in self.shared_state.photos if p.has_gps())
        total = len(self.shared_state.photos)
        missing = total - gps_count
        self.summary.setText(f"현장사진 {total}건 | GPS 확인 {gps_count}건 | 위치정보 없음 {missing}건")
        tone = "success" if total and missing == 0 else ("warning" if total else "neutral")
        self.page_header.set_status(f"사진 {total} · GPS {gps_count}", tone)
        self._show_selected()
