"""Config loading."""
import os
import yaml

DEFAULT_CONFIG = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.yaml")


def load_config(path=DEFAULT_CONFIG):
    with open(path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    # resolve relative paths against project root
    root = os.path.dirname(os.path.abspath(path))
    for key in ("out_dir", "work_dir"):
        if cfg.get(key) and not os.path.isabs(cfg[key]):
            cfg[key] = os.path.join(root, cfg[key])
    up = cfg.get("upload", {})
    for key in ("client_secrets", "token"):
        if up.get(key) and not os.path.isabs(up[key]):
            up[key] = os.path.join(root, up[key])
    for key in ('client_key','client_secret','refresh_token'):
        cfg['tiktok'][key] = os.getenv('TT_' + key.upper(), '')
    for key in ('topic','status_topic','report_topic','tiktok_topic'):
        cfg['notify']['ntfy'][key] = os.getenv('NTFY_' + key.upper(), '')
    cfg['discovery'] = {"Kai Cenat":"kaicenat","Fanum":"fanum","PlaqueBoyMax":"plaqueboymax","JasonTheWeen":"jasontheween","Sketch":"thesketchreal","xQc":"xqc","Marlon":"marlon","Duke Dennis":"dukedennis","Agent00":"agent00","IShowSpeed":"ishowspeed"}
    enabled = set(os.getenv('APPROVED_CREATORS','').split(','))
    for name,login in cfg['discovery'].items():
        if name in enabled:
            cfg['channels'].append(dict(name=name,url='https://www.twitch.tv/'+login,clips=5,period='LAST_WEEK'))
    return cfg
