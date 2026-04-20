import sys
from pathlib import Path

# 打包后：BASE_DIR = exe 所在目录，_MEIPASS = 临时解压目录（只读资源）
if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys.executable).parent
    _RESOURCE_DIR = Path(sys._MEIPASS)
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    _RESOURCE_DIR = BASE_DIR

# 读取类资源从 _MEIPASS（打包后的只读资源目录）
CONFIG_TEMPLATE = str(_RESOURCE_DIR / 'config' / 'config.ini')
PROJECT_INFO = str(_RESOURCE_DIR / 'pyproject.toml')

# 可写配置：优先用 exe 同级目录的 config/，不存在则从资源目录复制
_CONFIG_DIR = BASE_DIR / 'config'
_CONFIG_DIR.mkdir(exist_ok=True)
CONFIG_PATH = str(_CONFIG_DIR / 'config.ini')

# 首次运行时从资源目录复制默认配置
if not Path(CONFIG_PATH).exists() and Path(CONFIG_TEMPLATE).exists():
    import shutil
    shutil.copy2(CONFIG_TEMPLATE, CONFIG_PATH)
