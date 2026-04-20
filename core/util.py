import io
import json
import os
import platform
import re
import shutil
import subprocess
import time
from functools import wraps
from pathlib import Path

from PIL import Image
from jinja2 import Template

from core import _RESOURCE_DIR
from core.configs import templates_dir
from core.jinja2renders import vh, vw, auto_logo
from core.logger import logger

if platform.system() == 'Windows':
    EXIFTOOL_PATH = _RESOURCE_DIR / 'exiftool' / 'exiftool.exe'
    ENCODING = 'gbk'
elif shutil.which('exiftool') is not None:
    EXIFTOOL_PATH = shutil.which('exiftool')
    ENCODING = 'utf-8'
else:
    EXIFTOOL_PATH = _RESOURCE_DIR / 'exiftool' / 'exiftool'
    ENCODING = 'utf-8'


def _normalize_exif_keys(exif_dict):
    """
    兼容 exiftool 和模板之间的 key 名差异。
    模板中用的是 AperatureValue（拼写错误）、ShutterSpeed 等。
    exiftool 返回的是 ApertureValue（正确拼写）、ExposureTime 等。
    不同版本的 exiftool 还可能返回 Aperture、Shutter 等变体。
    """
    # ---- 光圈 ----
    aperture_val = (
        exif_dict.get('AperatureValue')
        or exif_dict.get('ApertureValue')
        or exif_dict.get('Aperture')
        or exif_dict.get('FNumber')
    )
    if aperture_val:
        exif_dict.setdefault('AperatureValue', aperture_val)
        exif_dict.setdefault('ApertureValue', aperture_val)
        exif_dict.setdefault('FNumber', aperture_val)

    # ---- 快门 ----
    shutter_val = (
        exif_dict.get('ShutterSpeed')
        or exif_dict.get('ShutterSpeedValue')
        or exif_dict.get('ExposureTime')
        or exif_dict.get('Shutter')
        or exif_dict.get('Exposure')
    )
    if shutter_val:
        exif_dict.setdefault('ShutterSpeed', shutter_val)
        exif_dict.setdefault('ShutterSpeedValue', shutter_val)
        exif_dict.setdefault('ExposureTime', shutter_val)


def get_exif(path) -> dict:
    """
    获取exif信息，优先使用 exiftool，失败时回退到 PIL 内置 EXIF
    :param path: 照片路径
    :return: exif信息
    """
    exif_dict = {}
    # 尝试 exiftool
    try:
        output_bytes = subprocess.check_output(
            [str(EXIFTOOL_PATH), '-d', '%Y-%m-%d %H:%M:%S%3f%z', path],
            timeout=3
        )
        output = output_bytes.decode('utf-8', errors='ignore')

        for line in output.splitlines():
            kv_pair = line.split(':')
            if len(kv_pair) < 2:
                continue
            key = kv_pair[0].strip()
            value = ':'.join(kv_pair[1:]).strip()
            key = re.sub(r'\s+', '', key)
            key = re.sub(r'/', '', key)
            exif_dict[key] = value
        for key, value in exif_dict.items():
            value_clean = ''.join(c for c in value if ord(c) < 128)
            exif_dict[key] = value_clean

        if exif_dict:
            _normalize_exif_keys(exif_dict)
            return exif_dict
    except Exception as e:
        logger.warning(f'exiftool 不可用，回退到 PIL EXIF: {e}')

    # 回退：使用 PIL 内置 EXIF 解析
    try:
        from PIL.ExifTags import Base as ExifBase

        img = Image.open(path)
        exif_data = img.getexif()

        def _fmt_rational(val):
            """将有理数/IFDRational 转为可读字符串，如 (28,10) -> '2.8'"""
            # IFDRational (PIL >= 10) has .numerator / .denominator
            if hasattr(val, 'numerator') and hasattr(val, 'denominator'):
                num, den = val.numerator, val.denominator
                if den == 0:
                    return str(num)
                result = num / den
                if result < 1 and result > 0:
                    from fractions import Fraction
                    return str(Fraction(num, den).limit_denominator(10000))
                return f"{result:g}"
            # 元组 (numerator, denominator)
            if isinstance(val, tuple) and len(val) == 2:
                num, den = val
                if den == 0:
                    return str(num)
                result = num / den
                if result < 1 and result > 0:
                    from fractions import Fraction
                    return str(Fraction(num, den).limit_denominator(10000))
                return f"{result:g}"
            # float — 尝试还原为分数
            if isinstance(val, float):
                if 0 < val < 1:
                    from fractions import Fraction
                    return str(Fraction(val).limit_denominator(10000))
                return f"{val:g}"
            return str(val)

        def _get_tag(exif_obj, tag_id):
            """优先从主 IFD 获取，找不到则从 Exif 子 IFD (0x8769) 获取"""
            val = exif_obj.get(tag_id)
            if val is not None:
                return val
            try:
                sub_ifd = exif_obj.get_ifd(0x8769)
                if tag_id in sub_ifd:
                    return sub_ifd[tag_id]
            except Exception:
                pass
            return None

        if exif_data:
            # 品牌
            make_val = _get_tag(exif_data, ExifBase.Make)
            if make_val:
                exif_dict['Make'] = str(make_val).strip()

            # 相机型号
            model_val = _get_tag(exif_data, ExifBase.Model)
            if model_val:
                exif_dict['CameraModelName'] = str(model_val).strip()

            # 镜头
            lens_val = _get_tag(exif_data, ExifBase.LensModel)
            if lens_val:
                exif_dict['LensModel'] = str(lens_val).split('\x00')[0].strip()

            # 光圈
            fnumber = _get_tag(exif_data, ExifBase.FNumber)
            if fnumber is not None:
                f_str = _fmt_rational(fnumber)
                exif_dict['FNumber'] = f_str
                exif_dict['AperatureValue'] = f_str
                exif_dict['ApertureValue'] = f_str

            # 快门速度
            exposure = _get_tag(exif_data, ExifBase.ExposureTime)
            if exposure is not None:
                e_str = _fmt_rational(exposure)
                exif_dict['ShutterSpeed'] = e_str
                exif_dict['ShutterSpeedValue'] = e_str
                exif_dict['ExposureTime'] = e_str

            # ISO
            iso = _get_tag(exif_data, ExifBase.ISOSpeedRatings)
            if iso is not None:
                exif_dict['ISO'] = str(int(iso))

            # 焦距 - 35mm等效
            fl35 = _get_tag(exif_data, ExifBase.FocalLengthIn35mmFilm)
            if fl35 is not None:
                exif_dict['FocalLengthIn35mmFormat'] = _fmt_rational(fl35)
            else:
                fl = _get_tag(exif_data, ExifBase.FocalLength)
                if fl is not None:
                    exif_dict['FocalLengthIn35mmFormat'] = _fmt_rational(fl)

            # 拍摄日期
            date_val = _get_tag(exif_data, ExifBase.DateTimeOriginal)
            if not date_val:
                date_val = _get_tag(exif_data, ExifBase.DateTimeDigitized)
            if not date_val:
                date_val = _get_tag(exif_data, ExifBase.DateTime)
            if date_val:
                date_str = str(date_val)
                exif_dict['DateTimeOriginal'] = date_str
                exif_dict['CreateDate'] = date_str
                exif_dict['DateCreated'] = date_str

            # 图片尺寸
            w = _get_tag(exif_data, ExifBase.ImageWidth)
            h = _get_tag(exif_data, ExifBase.ImageLength)
            exif_dict['ImageWidth'] = str(w if w else img.width)
            exif_dict['ImageHeight'] = str(h if h else img.height)

    except Exception as e:
        logger.error(f'PIL EXIF 解析也失败: {path} : {e}')

    _normalize_exif_keys(exif_dict)

    return exif_dict


def list_files(path: str, suffixes: set[str], depth: int = 0, max_depth: int = 20):
    """
    使用 pathlib 实现的版本

    Args:
        path: 要扫描的路径
        suffixes: 支持的文件后缀
        depth: 当前递归深度（内部使用）
        max_depth: 最大递归深度，防止无限递归
    """
    result = []
    root = Path(path).resolve()

    if not root.exists():
        return result

    # 防止递归过深
    if depth > max_depth:
        logger.warning(f"list_files: 达到最大递归深度 {max_depth}，跳过 {path}")
        return result

    try:
        # 分离文件夹和文件，分别排序
        items = list(root.iterdir())
        dirs = sorted([i for i in items if i.is_dir()], key=lambda x: x.name.lower(), reverse=True)
        files = sorted([i for i in items if i.is_file()], key=lambda x: (x.stat().st_mtime, x.name.lower()),
                       reverse=True)

        # 先处理文件夹
        for item in dirs:
            if item.name.startswith('.'):
                continue
            # 跳过符号链接，避免无限递归
            if item.is_symlink():
                continue
            children = list_files(str(item), suffixes, depth + 1, max_depth)
            if children:
                result.append({
                    'label': item.name,
                    'value': str(item),
                    'children': children,
                })

        # 再处理文件
        for item in files:
            if item.name.startswith('.'):
                continue
            if item.suffix.lower() in suffixes:
                result.append({
                    'label': item.name,
                    'value': str(item),
                    'is_file': True
                })

    except PermissionError:
        logger.debug(f"list_files: 权限不足，跳过 {path}")
    except Exception as e:
        logger.error(f"list_files: 扫描失败 {path}: {e}")

    return result


def log_rt(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        start_time = time.time()  # 记录开始时间
        result = func(*args, **kwargs)  # 调用被装饰的函数
        end_time = time.time()  # 记录结束时间
        elapsed_time = (end_time - start_time) * 1000  # 计算运行时间

        logger.debug(f"[monitor]api#{func.__name__} cost {elapsed_time:.2f}ms")
        return result

    return wrapper


def convert_heic_to_jpeg(path: str, quality: int = 90) -> io.BytesIO:
    """转换 HEIC 为 JPEG 字节流"""
    with Image.open(path) as img:
        if img.mode in ('RGBA', 'P', 'LA'):
            img = img.convert('RGB')

        buffer = io.BytesIO()
        img.save(buffer, format='JPEG', quality=quality)
        buffer.seek(0)
        return buffer


# ==================== 模板管理相关方法 ====================

def get_template_path(template_name: str) -> Path:
    """
    获取模板文件的完整路径

    Args:
        template_name: 模板名称（不含扩展名），如 "standard1"

    Returns:
        模板文件的完整 Path 对象
    """
    return templates_dir / f"{template_name}.json"


def get_template(template_name: str) -> Template:
    """
    读取并解析模板文件为 Jinja2 Template 对象

    Args:
        template_name: 模板名称（不含扩展名），如 "standard1"

    Returns:
        Jinja2 Template 对象，已注册 vh, vw, auto_logo 全局函数
    """
    template_path = get_template_path(template_name)
    with open(template_path, encoding='utf-8') as f:
        template_str = f.read()
    template = Template(template_str)
    template.globals['vh'] = vh
    template.globals['vw'] = vw
    template.globals['auto_logo'] = auto_logo
    return template


def get_template_content(template_name: str) -> str:
    """
    获取模板文件的内容（原始字符串）

    Args:
        template_name: 模板名称（不含扩展名），如 "standard1"

    Returns:
        模板文件的原始内容字符串
    """
    template_path = get_template_path(template_name)
    with open(template_path, encoding='utf-8') as f:
        return f.read()


def save_template(template_name: str, content: str) -> None:
    """
    保存模板文件

    Args:
        template_name: 模板名称（不含扩展名），如 "standard1"
        content: 模板内容（JSON 字符串）
    """
    template_path = get_template_path(template_name)
    # 确保目录存在
    template_path.parent.mkdir(parents=True, exist_ok=True)
    with open(template_path, 'w', encoding='utf-8') as f:
        f.write(content)


def create_template(template_name: str, content: str = '[]') -> None:
    """
    创建新的模板文件

    Args:
        template_name: 模板名称（不含扩展名），如 "my_template"
        content: 模板内容（JSON 字符串），默认为空数组 '[]'

    Raises:
        FileExistsError: 如果模板文件已存在
    """
    template_path = get_template_path(template_name)
    if template_path.exists():
        raise FileExistsError(f"模板 '{template_name}' 已存在")
    save_template(template_name, content)


def list_templates() -> list[str]:
    """
    列出所有可用的模板名称

    Returns:
        模板名称列表（不含扩展名）
    """
    if not templates_dir.exists():
        return []
    return [f.stem for f in templates_dir.glob('*.json')]
