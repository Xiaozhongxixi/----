import configparser
from pathlib import Path

import tomllib

from core import CONFIG_PATH, PROJECT_INFO, _RESOURCE_DIR

fonts_dir = _RESOURCE_DIR / 'config' / 'fonts'
logos_dir = _RESOURCE_DIR / 'config' / 'logos'
templates_dir = _RESOURCE_DIR / 'config' / 'templates'


def load_config() -> configparser.ConfigParser:
    config = configparser.ConfigParser()
    config.read(CONFIG_PATH, encoding='utf-8')
    return config


def load_project_info():
    with open(PROJECT_INFO, "rb") as f:
        data = tomllib.load(f)
    return data
