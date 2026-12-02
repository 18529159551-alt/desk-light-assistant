import os
import sys
from pathlib import Path


SOURCE_DIR = Path(__file__).resolve().parent.parent


def data_directory():
    override = os.environ.get("DESKLIGHT_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        local_app_data = os.environ.get("LOCALAPPDATA")
        root = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return root / "DeskLight"
    return SOURCE_DIR


def autostart_arguments():
    executable = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return [str(executable), "--minimized"]
    return [str(executable.with_name("pythonw.exe")), str(SOURCE_DIR / "launch_desk_light.py"), "--minimized"]


DATA_DIR = data_directory()
VOICE_MODEL_DIR = DATA_DIR / "desk-light-voice"
