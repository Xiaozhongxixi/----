import json
import os
import sys
from pathlib import Path

from core import _RESOURCE_DIR, CONFIG_PATH

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtGui import QPixmap, QIcon, QFont, QColor, QImage
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QCheckBox, QSlider, QComboBox,
    QScrollArea, QGridLayout, QFileDialog, QListWidget, QListWidgetItem,
    QProgressBar, QGroupBox, QFrame, QMessageBox, QSizePolicy,
)

from core.configs import load_config, load_project_info
from core.util import list_files, get_exif, get_template, list_templates
from core.logger import logger
from processor.core import start_process


# 模板预览图映射
TEMPLATE_PREVIEW_MAP = {
    "\u6807\u51c6\u6c34\u5370": "standard1.jpeg",
    "\u6807\u51c6\u6c34\u53702": "standard2.jpeg",
    "\u80cc\u666f\u6a21\u7cca": "blur.jpeg",
    "\u53f3\u4e0b\u89d2\u53c2\u6570": "normal1.jpeg",
    "logo\u5c45\u4e2d": "center_logo.jpeg",
    "\u5c3c\u5eb7\u4e13\u7528\u80cc\u666f\u6a21\u7cca": "nikon_blur.jpeg",
    "\u6587\u4ef6\u5939\u540d+\u53f3\u4e0b\u89d2\u53c2\u6570": "normal2.jpeg",
}

TEMPLATE_DESCRIPTIONS = {
    "\u6807\u51c6\u6c34\u5370": "EXIF\u6c34\u5370\uff1a\u76f8\u673a\u578b\u53f7\u3001\u955c\u5934\u3001\u53c2\u6570\u3001\u54c1\u724cLogo",
    "\u6807\u51c6\u6c34\u53702": "\u5347\u7ea7\u7248\uff1a\u589e\u52a0\u5706\u89d2\u548c\u9634\u5f71\u6548\u679c",
    "\u80cc\u666f\u6a21\u7cca": "\u6a21\u7cca\u80cc\u666f + \u6e05\u6670\u539e\u56fe\u53e0\u52a0",
    "\u53f3\u4e0b\u89d2\u53c2\u6570": "\u6781\u7b80\u98ce\u683c\uff1a\u53f3\u4e0b\u89d2\u663e\u793a\u53c2\u6570",
    "logo\u5c45\u4e2d": "\u54c1\u724cLogo\u5c45\u4e2d\u663e\u793a",
    "\u5c3c\u5eb7\u4e13\u7528\u80cc\u666f\u6a21\u7cca": "\u5c3c\u5eb7\u4e13\u5c5e\uff1a\u7ea2\u8272Z\u5b97\u9ad8\u4eae",
    "\u6587\u4ef6\u5939\u540d+\u53f3\u4e0b\u89d2\u53c2\u6570": "\u663e\u793a\u6587\u4ef6\u5939\u540d\u548c\u65e5\u671f",
}


# EXIF 关键字段：(exif key列表, 中文名, 是否必需)
EXIF_FIELDS = [
    (["CameraModelName"],  "\u76f8\u673a\u578b\u53f7",  True),
    (["Make"],             "\u54c1\u724c",              True),
    (["LensModel"],        "\u955c\u5934",              False),
    (["FocalLengthIn35mmFormat", "FocalLengthIn35mmFilm"], "\u7126\u8ddd(35mm)", False),
    (["FNumber", "AperatureValue", "ApertureValue"],   "\u5149\u5708",        False),
    (["ShutterSpeed", "ShutterSpeedValue", "ExposureTime"], "\u5feb\u95e8\u901f\u5ea6", False),
    (["ISO"],              "ISO",                       False),
    (["DateTimeOriginal", "CreateDate", "DateCreated"],"\u62cd\u6444\u65e5\u671f", False),
    (["ImageWidth"],       "\u56fe\u7247\u5bbd\u5ea6",  True),
    (["ImageHeight"],      "\u56fe\u7247\u9ad8\u5ea6",  True),
]


def _check_exif(exif, template_name):
    """检查 EXIF 信息完整性，返回 (found, missing, warnings)"""
    found = []
    missing = []
    warnings = []

    for keys, label, required in EXIF_FIELDS:
        val = ""
        for key in keys:
            if exif.get(key):
                val = exif[key]
                break
        if val:
            found.append((label, val))
        elif required:
            missing.append(label)

    # 额外检查：光圈/快门 至少要有一个
    has_aperture = bool(exif.get("FNumber") or exif.get("AperatureValue") or exif.get("ApertureValue"))
    has_shutter = bool(exif.get("ShutterSpeed") or exif.get("ShutterSpeedValue") or exif.get("ExposureTime"))
    if not has_aperture:
        warnings.append("\u65e0\u5149\u5708\u4fe1\u606f\uff0c\u6c34\u5370\u4e2d\u5c06\u663e\u793a\u201c-\u201d")
    if not has_shutter:
        warnings.append("\u65e0\u5feb\u95e8\u4fe1\u606f\uff0c\u6c34\u5370\u4e2d\u5c06\u663e\u793a\u201c-\u201d")

    # 日期检查
    date_keys = ["DateTimeOriginal", "CreateDate", "DigitalCreationDate",
                  "DateCreated", "DateTimeCreated", "DigitalCreationDateTime"]
    if not any(exif.get(k) for k in date_keys):
        warnings.append("\u65e0\u62cd\u6444\u65e5\u671f\uff0c\u6c34\u5370\u4e2d\u5c06\u663e\u793a\u9ed8\u8ba4\u503c")

    # Logo 检查
    if template_name in ("\u6807\u51c6\u6c34\u5370", "\u6807\u51c6\u6c34\u53702", "logo\u5c45\u4e2d"):
        if not exif.get("Make"):
            warnings.append("\u65e0\u54c1\u724c\u4fe1\u606f\uff0c\u5c06\u65e0\u6cd5\u81ea\u52a8\u5339\u914d\u54c1\u724cLogo")

    return found, missing, warnings


class PreviewThread(QThread):
    preview_ready = Signal(QPixmap, list, list, list)  # pixmap, found_exif, missing, warnings
    preview_error = Signal(str, list, list, list)  # error_msg, found_exif, missing, warnings

    def __init__(self, image_path, template_name):
        super().__init__()
        self.image_path = image_path
        self.template_name = template_name

    def run(self):
        exif = {}
        found, missing, warnings = [], [], []
        try:
            exif = get_exif(self.image_path)
            found, missing, warnings = _check_exif(exif, self.template_name)

            if missing:
                warnings.insert(0,
                    "\u7f3a\u5c11\u5fc5\u9700\u5b57\u6bb5: " + ", ".join(missing)
                    + " \uff0c\u53ef\u80fd\u5f71\u54cd\u6c34\u5370\u6548\u679c"
                )

            template = get_template(self.template_name)
            _input_path = Path(self.image_path)

            context = {
                'exif': exif,
                'filename': _input_path.stem,
                'file_dir': str(_input_path.parent.absolute()).replace('\\', '/'),
                'file_path': str(_input_path).replace('\\', '/'),
                'files': [self.image_path],
            }
            final_template = template.render(context)
            result_img = start_process(json.loads(final_template), self.image_path)
            result_img = result_img.convert("RGB")
            w, h = result_img.size
            max_w, max_h = 500, 600
            if w > max_w or h > max_h:
                ratio = min(max_w / w, max_h / h)
                w, h = int(w * ratio), int(h * ratio)
                from PIL import Image as PILImage
                result_img = result_img.resize((w, h), PILImage.LANCZOS)

            data = result_img.tobytes("raw", "RGB")
            qimg = QImage(data, w, h, w * 3, QImage.Format.Format_RGB888)
            pixmap = QPixmap.fromImage(qimg)
            self.preview_ready.emit(pixmap, found, missing, warnings)
        except Exception as e:
            if not found and not missing:
                found, missing, warnings = _check_exif(exif, self.template_name)
            warnings.append(f"\u751f\u6210\u5f02\u5e38: {e}")
            self.preview_error.emit(str(e), found, missing, warnings)


class ProcessThread(QThread):
    progress_signal = Signal(int, int, int, int, str)
    file_done_signal = Signal(str, str)
    all_done_signal = Signal(int, int, int)

    def __init__(self, files, input_folder, output_folder, template_name, override, quality, subsampling):
        super().__init__()
        self.files = files
        self.input_folder = input_folder
        self.output_folder = output_folder
        self.template_name = template_name
        self.override = override
        self.quality = quality
        self.subsampling = subsampling
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        template = get_template(self.template_name)
        total = len(self.files)
        success = skipped = failure = 0

        for idx, input_path in enumerate(self.files):
            if self._cancelled:
                break

            fname = os.path.basename(input_path)
            try:
                if not os.path.exists(input_path):
                    failure += 1
                    self.file_done_signal.emit(fname, "\u5931\u8d25")
                    self.progress_signal.emit(idx + 1, success, skipped, failure, fname)
                    continue

                relative_path = os.path.relpath(input_path, self.input_folder)
                # 在文件名后加上水印模板名称
                rel_dir = os.path.dirname(relative_path)
                rel_stem = os.path.splitext(os.path.basename(relative_path))[0]
                rel_ext = os.path.splitext(relative_path)[1]
                named_file = f"{rel_stem}_{self.template_name}{rel_ext}"
                output_path = os.path.join(self.output_folder, rel_dir, named_file) if rel_dir else os.path.join(self.output_folder, named_file)
                output_dir = os.path.dirname(output_path)

                if not os.path.exists(output_dir):
                    os.makedirs(output_dir)

                if os.path.exists(output_path) and not self.override:
                    skipped += 1
                    self.file_done_signal.emit(fname, "\u8df3\u8fc7")
                    self.progress_signal.emit(idx + 1, success, skipped, failure, fname)
                    continue

                _input_path = Path(input_path)
                context = {
                    'exif': get_exif(input_path),
                    'filename': _input_path.stem,
                    'file_dir': str(_input_path.parent.absolute()).replace('\\', '/'),
                    'file_path': str(_input_path).replace('\\', '/'),
                    'files': self.files,
                }
                final_template = template.render(context)
                start_process(json.loads(final_template), input_path, output_path=output_path)
                success += 1
                self.file_done_signal.emit(fname, "\u5b8c\u6210")
            except Exception as e:
                logger.error(f"\u5904\u7406\u6587\u4ef6\u5931\u8d25 {input_path}: {e}")
                failure += 1
                self.file_done_signal.emit(fname, "\u5931\u8d25")

            self.progress_signal.emit(idx + 1, success, skipped, failure, fname)

        self.all_done_signal.emit(success, skipped, failure)


class TemplateCard(QFrame):
    clicked = Signal(str)

    def __init__(self, template_name, preview_path, description, parent=None):
        super().__init__(parent)
        self.template_name = template_name
        self.selected = False
        self.setFixedSize(160, 180)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFrameShape(QFrame.Shape.NoFrame)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.img_label = QLabel()
        self.img_label.setFixedSize(148, 110)
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_label.setStyleSheet("border-radius: 6px; background: #f1f5f9;")
        if preview_path and os.path.exists(preview_path):
            pix = QPixmap(preview_path)
            if not pix.isNull():
                if pix.width() > 300 or pix.height() > 300:
                    pix = pix.scaled(300, 225, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                self.img_label.setPixmap(
                    pix.scaled(148, 110, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
                )
        layout.addWidget(self.img_label)

        name_label = QLabel(template_name)
        name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_label.setStyleSheet("font-size: 12px; font-weight: bold; color: #1e293b;")
        layout.addWidget(name_label)

        desc_label = QLabel(description)
        desc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc_label.setWordWrap(True)
        desc_label.setStyleSheet("font-size: 10px; color: #64748b;")
        layout.addWidget(desc_label)

        self._update_style()

    def set_selected(self, selected):
        self.selected = selected
        self._update_style()

    def _update_style(self):
        if self.selected:
            self.setStyleSheet(
                "TemplateCard { border: 2px solid #0ea5e9; border-radius: 10px; background: #f0f9ff; }"
            )
        else:
            self.setStyleSheet(
                "TemplateCard { border: 2px solid #e2e8f0; border-radius: 10px; background: white; }"
                "TemplateCard:hover { border-color: #94a3b8; background: #f8fafc; }"
            )

    def mousePressEvent(self, event):
        self.clicked.emit(self.template_name)
        super().mousePressEvent(event)


class TemplateSelector(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        container = QWidget()
        self.grid_layout = QGridLayout(container)
        self.grid_layout.setSpacing(10)
        self.grid_layout.setContentsMargins(8, 8, 8, 8)

        self.setWidget(container)
        self.cards = {}
        self.selected_template = None
        self.on_selection_changed = None

    def populate(self, templates, static_dir):
        for card in self.cards.values():
            card.setParent(None)
            card.deleteLater()
        self.cards.clear()

        for idx, tpl_name in enumerate(templates):
            preview_file = TEMPLATE_PREVIEW_MAP.get(tpl_name, "")
            preview_path = os.path.join(static_dir, preview_file) if preview_file else ""
            desc = TEMPLATE_DESCRIPTIONS.get(tpl_name, "")
            card = TemplateCard(tpl_name, preview_path, desc, parent=self.widget())
            card.clicked.connect(self._on_card_clicked)
            row, col = divmod(idx, 2)
            self.grid_layout.addWidget(card, row, col)
            self.cards[tpl_name] = card

    def select_template(self, name):
        for tpl_name, card in self.cards.items():
            card.set_selected(tpl_name == name)
        self.selected_template = name
        if self.on_selection_changed:
            self.on_selection_changed(name)

    def _on_card_clicked(self, name):
        self.select_template(name)


# ========== 样式表 ==========
STYLESHEET = """
QMainWindow { background: #f1f5f9; }

QGroupBox {
    font-weight: bold;
    font-size: 13px;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    margin-top: 1.5em;
    padding: 28px 8px 8px 8px;
    background: white;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    top: 6px;
    padding: 0 8px;
    color: #334155;
    background: white;
}

QLabel { color: #1e293b; font-size: 13px; }

QPushButton {
    background: #0ea5e9;
    color: white;
    border: none;
    border-radius: 6px;
    padding: 8px 16px;
    font-weight: bold;
    font-size: 13px;
}
QPushButton:hover { background: #0284c7; }
QPushButton:pressed { background: #0369a1; }
QPushButton:disabled { background: #94a3b8; }
QPushButton#dangerBtn { background: #ef4444; }
QPushButton#dangerBtn:hover { background: #dc2626; }
QPushButton#successBtn { background: #10b981; }
QPushButton#successBtn:hover { background: #059669; }
QPushButton#browseBtn { background: #64748b; padding: 6px 12px; font-size: 12px; }
QPushButton#browseBtn:hover { background: #475569; }

QLineEdit {
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 13px;
    color: #1e293b;
    background: #f8fafc;
}
QLineEdit:focus { border-color: #0ea5e9; background: white; }

QComboBox {
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 13px;
    color: #1e293b;
    background: white;
}

QCheckBox { font-size: 13px; spacing: 6px; color: #1e293b; }

QSlider::groove:horizontal { height: 6px; background: #e2e8f0; border-radius: 3px; }
QSlider::handle:horizontal { width: 16px; height: 16px; margin: -5px 0; background: #0ea5e9; border-radius: 8px; }
QSlider::sub-page:horizontal { background: #0ea5e9; border-radius: 3px; }

QProgressBar {
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    text-align: center;
    background: #f1f5f9;
    font-weight: bold;
    font-size: 12px;
    min-height: 20px;
    color: #1e293b;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0ea5e9, stop:1 #06b6d4);
    border-radius: 5px;
}

QListWidget {
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    background: white;
    font-size: 13px;
    color: #1e293b;
}
QListWidget::item { padding: 4px 8px; color: #1e293b; }
QListWidget::item:selected { background: #e0f2fe; color: #0369a1; }

QLabel#previewLabel {
    border: 2px dashed #e2e8f0;
    border-radius: 10px;
    background: #f8fafc;
    color: #94a3b8;
    font-size: 13px;
}
QLabel#statsLabel { font-size: 12px; color: #64748b; }
QLabel#titleLabel { font-size: 12px; color: #475569; font-weight: bold; }
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.config = load_config()
        self.project_info = load_project_info()
        self.process_thread = None
        self.preview_thread = None
        self.all_file_paths = []

        self.setWindowTitle("嘻嘻小钟の水印工具")
        self.setMinimumSize(1100, 700)
        self.resize(1200, 780)

        icon_path = str(_RESOURCE_DIR / "static" / "logo.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.setStyleSheet(STYLESHEET)

        self._init_ui()
        self._load_config()

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(12)

        main_layout.addWidget(self._create_left_panel(), 0)
        main_layout.addWidget(self._create_center_panel(), 1)
        main_layout.addWidget(self._create_right_panel(), 1)

    # ========== 左侧：配置 ==========

    def _create_left_panel(self):
        group = QGroupBox("\u914d\u7f6e\u7ba1\u7406")
        layout = QVBoxLayout(group)
        layout.setSpacing(8)

        # 输入文件夹
        lbl = QLabel("\u8f93\u5165\u6587\u4ef6\u5939")
        lbl.setObjectName("titleLabel")
        layout.addWidget(lbl)

        input_row = QHBoxLayout()
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("\u9009\u62e9\u56fe\u7247\u6240\u5728\u6587\u4ef6\u5939...")
        btn = QPushButton("\u6d4f\u89c8")
        btn.setObjectName("browseBtn")
        btn.clicked.connect(self._browse_input)
        input_row.addWidget(self.input_edit, 1)
        input_row.addWidget(btn)
        layout.addLayout(input_row)

        # 输出文件夹
        lbl = QLabel("\u8f93\u51fa\u6587\u4ef6\u5939")
        lbl.setObjectName("titleLabel")
        layout.addWidget(lbl)

        output_row = QHBoxLayout()
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("\u9009\u62e9\u8f93\u51fa\u6587\u4ef6\u5939...")
        btn = QPushButton("\u6d4f\u89c8")
        btn.setObjectName("browseBtn")
        btn.clicked.connect(self._browse_output)
        output_row.addWidget(self.output_edit, 1)
        output_row.addWidget(btn)
        layout.addLayout(output_row)

        # 覆盖
        self.override_check = QCheckBox("\u8986\u76d6\u5df2\u5b58\u5728\u7684\u6587\u4ef6")
        layout.addWidget(self.override_check)

        # 质量
        lbl = QLabel("\u8f93\u51fa\u8d28\u91cf")
        lbl.setObjectName("titleLabel")
        layout.addWidget(lbl)

        quality_row = QHBoxLayout()
        self.quality_slider = QSlider(Qt.Orientation.Horizontal)
        self.quality_slider.setRange(60, 100)
        self.quality_slider.setValue(75)
        self.quality_label = QLabel("75%")
        self.quality_label.setFixedWidth(40)
        self.quality_label.setStyleSheet("font-weight: bold; color: #0ea5e9; font-size: 13px;")
        self.quality_slider.valueChanged.connect(lambda v: self.quality_label.setText(f"{v}%"))
        quality_row.addWidget(self.quality_slider)
        quality_row.addWidget(self.quality_label)
        layout.addLayout(quality_row)

        # 介绍文字
        intro_label = QLabel(
            "这里是嘻嘻小钟根据开源水印开发的\n"
            "为用户便捷添加水印的程序，\n"
            "拥有丰富水印供大家选择。\n"
            "\n"
            "市面上添加水印的软件价格不菲，\n"
            "开发这个工具方便你我。\n"
            "\n"
            "敬为开发这个程序烧掉了价值50元的tokens！\n"
            "如果有改进建议，\n"
            "欢迎加v：a2564469603!\n"
            "\n"
            "　　　　　　　　　　——嘻嘻小钟\n"
            "　　　　　　　　　　 2026.4.19"
        )
        intro_label.setWordWrap(True)
        intro_label.setStyleSheet(
            "font-size: 11px; color: #94a3b8; padding: 8px 4px; "
            "line-height: 1.6;"
        )
        intro_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        layout.addWidget(intro_label, 1)

        # 底部
        self.file_count_label = QLabel("\u672a\u52a0\u8f7d\u6587\u4ef6")
        self.file_count_label.setObjectName("statsLabel")
        self.file_count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.file_count_label)

        refresh_btn = QPushButton("\u626b\u63cf\u6587\u4ef6")
        refresh_btn.clicked.connect(self._scan_files)
        layout.addWidget(refresh_btn)

        group.setFixedWidth(260)
        return group

    # ========== 中间：模板 + 文件列表 ==========

    def _create_center_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # 模板
        tpl_group = QGroupBox("\u6c34\u5370\u6a21\u677f\u9009\u62e9")
        tpl_layout = QVBoxLayout(tpl_group)

        tpl_row = QHBoxLayout()
        lbl = QLabel("\u5f53\u524d\u6a21\u677f:")
        lbl.setObjectName("titleLabel")
        tpl_row.addWidget(lbl)
        self.template_combo = QComboBox()
        self.template_combo.currentTextChanged.connect(self._on_combo_changed)
        tpl_row.addWidget(self.template_combo, 1)
        tpl_layout.addLayout(tpl_row)

        self.template_selector = TemplateSelector()
        self.template_selector.on_selection_changed = self._on_template_selected
        tpl_layout.addWidget(self.template_selector)

        layout.addWidget(tpl_group, 3)

        # 文件列表
        file_group = QGroupBox("\u6587\u4ef6\u5217\u8868")
        file_layout = QVBoxLayout(file_group)

        btn_row = QHBoxLayout()
        sel_all = QPushButton("\u5168\u9009")
        sel_all.clicked.connect(self._select_all)
        desel_all = QPushButton("\u53d6\u6d88\u5168\u9009")
        desel_all.clicked.connect(self._deselect_all)
        btn_row.addWidget(sel_all)
        btn_row.addWidget(desel_all)
        btn_row.addStretch()
        self.selected_count_label = QLabel("0 \u5df2\u9009\u4e2d")
        self.selected_count_label.setObjectName("statsLabel")
        btn_row.addWidget(self.selected_count_label)
        file_layout.addLayout(btn_row)

        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.file_list.itemChanged.connect(self._on_item_changed)
        file_layout.addWidget(self.file_list)

        layout.addWidget(file_group, 2)

        return panel

    # ========== 右侧：预览 + EXIF + 处理 ==========

    def _create_right_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # 预览
        preview_group = QGroupBox("\u6c34\u5370\u6548\u679c\u9884\u89c8")
        preview_layout = QVBoxLayout(preview_group)

        self.preview_label = QLabel("\u9009\u62e9\u56fe\u7247\u548c\u6a21\u677f\u540e\n\u70b9\u51fb\u201c\u751f\u6210\u9884\u89c8\u201d\u67e5\u770b\u6548\u679c")
        self.preview_label.setObjectName("previewLabel")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(200)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        preview_layout.addWidget(self.preview_label, 1)

        # EXIF 信息面板
        self.exif_info_label = QLabel("")
        self.exif_info_label.setWordWrap(True)
        self.exif_info_label.setStyleSheet(
            "font-size: 11px; color: #475569; background: #f8fafc; "
            "border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px;"
        )
        self.exif_info_label.setTextFormat(Qt.TextFormat.RichText)
        self.exif_info_label.setVisible(False)
        preview_layout.addWidget(self.exif_info_label)

        preview_btn = QPushButton("\u751f\u6210\u9884\u89c8")
        preview_btn.setObjectName("successBtn")
        preview_btn.clicked.connect(self._generate_preview)
        preview_layout.addWidget(preview_btn)

        layout.addWidget(preview_group, 1)

        # 处理
        process_group = QGroupBox("\u6279\u91cf\u5904\u7406")
        process_layout = QVBoxLayout(process_group)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        process_layout.addWidget(self.progress_bar)

        self.process_status = QLabel("\u5c31\u7eea")
        self.process_status.setObjectName("statsLabel")
        self.process_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        process_layout.addWidget(self.process_status)

        self.stats_label = QLabel("")
        self.stats_label.setObjectName("statsLabel")
        self.stats_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        process_layout.addWidget(self.stats_label)

        btn_row = QHBoxLayout()
        self.start_btn = QPushButton("\u5f00\u59cb\u5904\u7406")
        self.start_btn.setObjectName("successBtn")
        self.start_btn.clicked.connect(self._start_processing)
        self.cancel_btn = QPushButton("\u53d6\u6d88")
        self.cancel_btn.setObjectName("dangerBtn")
        self.cancel_btn.clicked.connect(self._cancel_processing)
        self.cancel_btn.setVisible(False)
        btn_row.addWidget(self.start_btn)
        btn_row.addWidget(self.cancel_btn)
        process_layout.addLayout(btn_row)

        layout.addWidget(process_group, 0)

        return panel

    # ========== 配置加载 ==========

    def _load_config(self):
        self.input_edit.setText(self.config.get('DEFAULT', 'input_folder'))
        self.output_edit.setText(self.config.get('DEFAULT', 'output_folder'))
        self.override_check.setChecked(self.config.getboolean('DEFAULT', 'override_existed'))
        self.quality_slider.setValue(self.config.getint('DEFAULT', 'quality'))

        current_tpl = self.config.get('render', 'template_name')
        templates = list_templates()

        self.template_combo.clear()
        self.template_combo.addItems(templates)

        static_dir = str(_RESOURCE_DIR / "static")
        self.template_selector.populate(templates, static_dir)

        if current_tpl in templates:
            self.template_combo.setCurrentText(current_tpl)
            self.template_selector.select_template(current_tpl)

        QTimer.singleShot(200, self._scan_files)

    # ========== 文件夹浏览 ==========

    def _browse_input(self):
        folder = QFileDialog.getExistingDirectory(self, "\u9009\u62e9\u8f93\u5165\u6587\u4ef6\u5939", self.input_edit.text())
        if folder:
            self.input_edit.setText(folder)
            self._scan_files()

    def _browse_output(self):
        folder = QFileDialog.getExistingDirectory(self, "\u9009\u62e9\u8f93\u51fa\u6587\u4ef6\u5939", self.output_edit.text())
        if folder:
            self.output_edit.setText(folder)

    # ========== 文件扫描 ==========

    def _scan_files(self):
        input_folder = self.input_edit.text().strip()
        if not input_folder or not os.path.isdir(input_folder):
            self.file_list.clear()
            self.file_count_label.setText("\u8f93\u5165\u8def\u5f84\u65e0\u6548")
            return

        suffixes = set(self.config.get('DEFAULT', 'supported_file_suffixes').split(','))
        files = list_files(input_folder, suffixes)

        self.file_list.clear()
        self.all_file_paths = []
        self._populate_tree(files)

        count = len(self.all_file_paths)
        self.file_count_label.setText(f"\u5171 {count} \u4e2a\u6587\u4ef6")
        self._update_count()

    def _populate_tree(self, nodes):
        for node in nodes:
            if node.get('is_file'):
                item = QListWidgetItem(node['label'])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                item.setData(Qt.ItemDataRole.UserRole, node['value'])
                self.file_list.addItem(item)
                self.all_file_paths.append(node['value'])
            elif node.get('children'):
                folder_item = QListWidgetItem(f"\U0001f4c1 {node['label']}")
                folder_item.setFlags(Qt.ItemFlag.NoItemFlags)
                folder_item.setForeground(QColor("#94a3b8"))
                folder_item.setFont(QFont("", -1, QFont.Weight.Bold))
                self.file_list.addItem(folder_item)
                self._populate_tree(node['children'])

    def _get_selected(self):
        selected = []
        for i in range(self.file_list.count()):
            item = self.file_list.item(i)
            if item.checkState() == Qt.CheckState.Checked and item.data(Qt.ItemDataRole.UserRole):
                selected.append(item.data(Qt.ItemDataRole.UserRole))
        return selected

    def _select_all(self):
        for i in range(self.file_list.count()):
            item = self.file_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole):
                item.setCheckState(Qt.CheckState.Checked)

    def _deselect_all(self):
        for i in range(self.file_list.count()):
            item = self.file_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole):
                item.setCheckState(Qt.CheckState.Unchecked)

    def _on_item_changed(self, item):
        self._update_count()

    def _update_count(self):
        count = len(self._get_selected())
        self.selected_count_label.setText(f"{count} \u5df2\u9009\u4e2d")

    # ========== 模板选择 ==========

    def _on_combo_changed(self, name):
        if name:
            self.template_selector.select_template(name)

    def _on_template_selected(self, name):
        if name:
            self.template_combo.setCurrentText(name)
            self.config.set('render', 'template_name', name)
            try:
                with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
                    self.config.write(f)
            except Exception:
                pass

    # ========== 预览 ==========

    def _generate_preview(self):
        selected_files = self._get_selected()
        template_name = self.template_combo.currentText()

        if not selected_files:
            self.preview_label.setText("\u8bf5\u5148\u9009\u62e9\u81f3\u5c11\u4e00\u4e2a\u6587\u4ef6")
            return
        if not template_name:
            self.preview_label.setText("\u8bf5\u5148\u9009\u62e9\u4e00\u4e2a\u6c34\u5370\u6a21\u677f")
            return

        image_path = selected_files[0]
        self.preview_label.setText("\u6b63\u5728\u626b\u63cfEXIF\u4fe1\u606f\u5e76\u751f\u6210\u9884\u89c8...")
        self.exif_info_label.setVisible(False)

        if self.preview_thread and self.preview_thread.isRunning():
            self.preview_thread.terminate()
            self.preview_thread.wait()

        self.preview_thread = PreviewThread(image_path, template_name)
        self.preview_thread.preview_ready.connect(self._on_preview_ready)
        self.preview_thread.preview_error.connect(self._on_preview_error)
        self.preview_thread.start()

    def _build_exif_html(self, found, missing, warnings):
        parts = []
        if found:
            parts.append("<b>\u2705 \u5df2\u83b7\u53d6\u7684EXIF\u4fe1\u606f\uff1a</b>")
            for label, val in found:
                parts.append(f"&nbsp;&nbsp;\u2022 {label}: <b>{val}</b>")
        if missing:
            parts.append("")
            parts.append("<b>\u274c \u7f3a\u5931\u5fc5\u9700\u5b57\u6bb5\uff1a</b>")
            for label in missing:
                parts.append(f"&nbsp;&nbsp;\u2022 <font color='red'><b>{label}</b></font> \u672a\u627e\u5230")
        if warnings:
            parts.append("")
            parts.append("<b>\u26a0\ufe0f \u6ce8\u610f\uff1a</b>")
            for w in warnings:
                parts.append(f"&nbsp;&nbsp;\u2022 {w}")
        return "<br>".join(parts)

    def _on_preview_ready(self, pixmap, found, missing, warnings):
        self.preview_label.setPixmap(
            pixmap.scaled(
                self.preview_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        html = self._build_exif_html(found, missing, warnings)
        if html:
            self.exif_info_label.setText(html)
            self.exif_info_label.setVisible(True)

    def _on_preview_error(self, error_msg, found, missing, warnings):
        self.preview_label.setText(
            f"\u9884\u89c8\u751f\u6210\u5931\u8d25\n\n"
            f"\u9519\u8bef\u4fe1\u606f\uff1a{error_msg}"
        )
        html = self._build_exif_html(found, missing, warnings)
        if html:
            self.exif_info_label.setText(html)
            self.exif_info_label.setVisible(True)

    # ========== 批量处理 ==========

    def _start_processing(self):
        selected_files = self._get_selected()
        if not selected_files:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf5\u5148\u9009\u62e9\u8981\u5904\u7406\u7684\u6587\u4ef6")
            return

        input_folder = self.input_edit.text().strip()
        output_folder = self.output_edit.text().strip()
        if not input_folder or not output_folder:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf5\u8bbe\u7f6e\u8f93\u5165\u548c\u8f93\u51fa\u6587\u4ef6\u5939")
            return

        template_name = self.template_combo.currentText()
        if not template_name:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf5\u5148\u9009\u62e9\u6c34\u5370\u6a21\u677f")
            return

        # 确保输出目录存在
        if not os.path.exists(output_folder):
            os.makedirs(output_folder)

        # 保存配置
        self.config.set('DEFAULT', 'input_folder', input_folder)
        self.config.set('DEFAULT', 'output_folder', output_folder)
        self.config.set('DEFAULT', 'override_existed', str(self.override_check.isChecked()))
        self.config.set('DEFAULT', 'quality', str(self.quality_slider.value()))
        try:
            with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
                self.config.write(f)
        except Exception:
            pass

        self.progress_bar.setValue(0)
        self.start_btn.setVisible(False)
        self.cancel_btn.setVisible(True)
        self.process_status.setText("\u6b63\u5728\u5904\u7406...")

        self.process_thread = ProcessThread(
            selected_files,
            input_folder,
            output_folder,
            template_name,
            self.override_check.isChecked(),
            self.quality_slider.value(),
            self.config.getint('DEFAULT', 'subsampling'),
        )
        self.process_thread.progress_signal.connect(self._on_progress)
        self.process_thread.file_done_signal.connect(self._on_file_done)
        self.process_thread.all_done_signal.connect(self._on_all_done)
        self.process_thread.start()

    def _cancel_processing(self):
        if self.process_thread and self.process_thread.isRunning():
            self.process_thread.cancel()
            self.process_status.setText("\u6b63\u5728\u53d6\u6d88...")

    def _on_progress(self, processed, success, skipped, failure, current_file):
        total = len(self._get_selected())
        pct = int((processed / total) * 100) if total > 0 else 0
        self.progress_bar.setValue(pct)
        self.process_status.setText(f"\u6b63\u5728\u5904\u7406: {current_file}")
        self.stats_label.setText(f"\u6210\u529f: {success}  \u8df3\u8fc7: {skipped}  \u5931\u8d25: {failure}")

    def _on_file_done(self, filename, status):
        logger.debug(f"{status}: {filename}")

    def _on_all_done(self, success, skipped, failure):
        self.progress_bar.setValue(100)
        total = success + skipped + failure
        self.process_status.setText("\u5904\u7406\u5b8c\u6210!")
        self.stats_label.setText(f"\u5171 {total} \u4e2a | \u6210\u529f: {success}  \u8df3\u8fc7: {skipped}  \u5931\u8d25: {failure}")
        self.start_btn.setVisible(True)
        self.cancel_btn.setVisible(False)

        QMessageBox.information(
            self, "\u5904\u7406\u5b8c\u6210",
            f"\u5171\u5904\u7406 {total} \u4e2a\u6587\u4ef6\n"
            f"\u6210\u529f: {success}\n"
            f"\u8df3\u8fc7: {skipped}\n"
            f"\u5931\u8d25: {failure}"
        )


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == '__main__':
    main()
