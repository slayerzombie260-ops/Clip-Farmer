"""Batch-done notifications to your phone.

Supported providers (set `notify.provider` in config.yaml):
  - "sent":   Sent (sent.dm) SMS. Needs SENT_API_KEY / SENT_PROJECT_ID env vars
              or api_key/project_id here, plus `from_number` and `to_number`.
  - "twilio": Twilio SMS. Needs account_sid, auth_token (or TWILIO_AUTH_TOKEN
              env var), from_number, to_number.
  - "ntfy":   Free push-to-phone via ntfy.sh. Needs just a `topic` you picked
              in the ntfy phone app.
  - "none":   disabled.
"""
import os
import ssl
import urllib.request

try:
    import certifi
    _CA = certifi.where()
except ImportError:
    _CA = None


def _ssl_context():
    return ssl.create_default_context(cafile=_CA)


def send_sms_sent(cfg, message):
    import base64
    import json

    api_key = cfg.get("api_key") or os.environ["SENT_API_KEY"]
    project_id = cfg.get("project_id") or os.environ["SENT_PROJECT_ID"]
    body = json.dumps({
        "project_id": project_id,
        "to": [cfg["to_number"]],
        "from": cfg["from_number"],
        "text": message,
    }).encode()
    req = urllib.request.Request(
        "https://api.sent.dm/v1/messages",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"Sent API returned {resp.status}")


def send_sms_twilio(cfg, message):
    import base64
    import urllib.parse

    auth_token = cfg.get("auth_token") or os.environ.get("TWILIO_AUTH_TOKEN")
    if not auth_token:
        raise RuntimeError("Twilio auth_token missing (config or TWILIO_AUTH_TOKEN env)")
    sid = cfg["account_sid"]
    data = urllib.parse.urlencode({
        "To": cfg["to_number"],
        "From": cfg["from_number"],
        "Body": message[:1500],
    }).encode()
    req = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        data=data,
        headers={
            "Authorization": "Basic " + base64.b64encode(f"{sid}:{auth_token}".encode()).decode(),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"Twilio API returned {resp.status}")


def send_ntfy(cfg, message, topic=None):
    topic = topic or cfg["topic"]
    import re
    if not re.fullmatch('[A-Za-z0-9_-]{1,64}', topic or ''):
        raise ValueError('Missing or invalid ntfy topic')
    headers = {'Title':'Clip Farmer','Tags':'film_clapper','Click':'https://github.com/slayerzombie260-ops/Clip-Farmer/actions'}
    if os.getenv('NTFY_TOKEN'):
        headers['Authorization'] = 'Bearer ' + os.environ['NTFY_TOKEN']
    req = urllib.request.Request(
        f"https://ntfy.sh/{topic}",
        data=message.encode(),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"ntfy returned {resp.status}")


def notify(cfg, message, topic=None):
    """Send `message` to the phone per config['notify']. Never raises.

    `topic` overrides the ntfy topic (used to route TikTok messages to a
    separate topic: notify.tiktok_topic in config.yaml).
    """
    provider = (cfg.get("provider") or "none").lower()
    if provider == "none":
        return False
    try:
        if provider == "sent":
            send_sms_sent(cfg["sent"], message)
        elif provider == "twilio":
            send_sms_twilio(cfg["twilio"], message)
        elif provider == "ntfy":
            import time
            for delay in (0, 2, 6):
                time.sleep(delay)
                try:
                    send_ntfy(cfg['ntfy'], message, topic=topic)
                    break
                except Exception:
                    if delay == 6:
                        raise
        else:
            print(f"  (notify: unknown provider {provider!r}, skipping)")
            return False
        return True
    except Exception as e:
        print("::warning::Notification failed", type(e).__name__)
        return False


def notify_tiktok(cfg, message):
    """TikTok-specific notification, routed to its own ntfy topic if set."""
    t_cfg = cfg.get("tiktok_topic") or cfg.get("ntfy", {}).get("tiktok_topic")
    return notify(cfg, f"[TikTok] {message}", topic=t_cfg)


def notify_status(cfg, message):
    """On-demand status reports, routed to their own ntfy topic if set."""
    s_cfg = cfg.get("status_topic") or cfg.get("ntfy", {}).get("status_topic")
    return notify(cfg, message, topic=s_cfg)


def notify_report(cfg, message):
    """Weekly retention report, routed to its own ntfy topic if set."""
    r_cfg = cfg.get("report_topic") or cfg.get("ntfy", {}).get("report_topic")
    return notify(cfg, message, topic=r_cfg)  # report messages already carry the [Report] prefix
