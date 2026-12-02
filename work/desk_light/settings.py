import json
from dataclasses import asdict

from .paths import DATA_DIR
from .rules import Config, validate_auto_presets, validate_config

PATH = DATA_DIR / "desk-light-settings.json"


def load(path=PATH):
    if not path.is_file():
        return Config()
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        defaults = asdict(Config())
        values = {key: stored[key] for key in defaults
                  if key in stored and type(stored[key]) is type(defaults[key])}
        if "auto_presets" in values:
            try:
                validate_auto_presets(values["auto_presets"])
            except ValueError:
                values.pop("auto_presets")
        return validate_config(Config(**values))
    except (TypeError, ValueError, OSError):
        return Config()


def save(config, path=PATH):
    validate_config(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(asdict(config), ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(path)
