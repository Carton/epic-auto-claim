#!/usr/bin/env python3
"""Vision-model client for the hCaptcha solver: any OpenAI-compatible chat-completions API.

  vision.py test [IMAGE]     one round trip to verify the key, model and image input
  vision.py models           list the model ids the key can use

The key and model live in the repo-wide data/config.json (gitignored), section "vision":
  {"vision": {"api_key": "sk-...", "base_url": "https://api.openai.com/v1", "model": "gpt-4o"}}
base_url is optional and defaults to the official OpenAI API, so a compatible relay works too;
api_key may also come from the OPENAI_API_KEY environment variable. Keep the file 600. The
solver calls this only when a challenge is actually on screen.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.realpath(__file__))
CONFIG = os.path.join(HERE, "..", "config.json")
DEFAULT_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o"


def config():
    """{api_key, base_url, model} from data/config.json; api_key falls back to OPENAI_API_KEY."""
    try:
        cfg = json.load(open(CONFIG))
    except FileNotFoundError:
        raise RuntimeError('%s is missing; create it with a "vision" section: '
                           '{"api_key": "sk-...", "base_url": "https://api.openai.com/v1", "model": "gpt-4o"} '
                           "and chmod 600" % CONFIG) from None
    except ValueError as e:
        raise RuntimeError("%s is not valid JSON: %s" % (CONFIG, e)) from None
    if isinstance(cfg, dict) and isinstance(cfg.get("vision"), dict):
        cfg = cfg["vision"]
    if not isinstance(cfg, dict):
        raise RuntimeError("%s has no \"vision\" object" % CONFIG)
    cfg["api_key"] = cfg.get("api_key") or os.environ.get("OPENAI_API_KEY", "")
    cfg.setdefault("base_url", DEFAULT_BASE)
    cfg.setdefault("model", DEFAULT_MODEL)
    if not cfg["api_key"]:
        raise RuntimeError("%s has no vision.api_key (and OPENAI_API_KEY is not set)" % CONFIG)
    cfg["base_url"] = cfg["base_url"].rstrip("/")
    return cfg


def post(body, timeout):
    cfg = config()
    req = urllib.request.Request(cfg["base_url"] + "/chat/completions", data=json.dumps(body).encode(),
                                 method="POST", headers={"Content-Type": "application/json",
                                                         "Authorization": "Bearer " + cfg["api_key"]})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read()), time.time() - t0
    except urllib.error.HTTPError as e:
        raise RuntimeError("vision API HTTP %s: %s" % (e.code, e.read().decode(errors="replace")[:500])) from None
    except urllib.error.URLError as e:
        raise RuntimeError("vision API unreachable: %s" % e.reason) from None


def chat(model, images, messages, timeout=150, max_tokens=4000, json_mode=True):
    """Send a conversation; `images` (file paths) go in front of the first message.

    Returns (text, seconds). Two API quirks are retried once: models without json mode lose the
    response_format, and reasoning models want max_completion_tokens instead of max_tokens.
    """
    if model is None:
        model = config()["model"]
    msgs = [dict(m, content=list(m["content"]) if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}])
            for m in messages]
    if images:
        msgs[0]["content"] = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(open(p, "rb").read()).decode()}}
                              for p in images] + msgs[0]["content"]
    body = {"model": model, "messages": msgs}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    for attempt in range(3):
        sent = dict(body)
        if attempt == 0:
            sent["max_tokens"] = max_tokens
        elif attempt == 1:  # reasoning models reject max_tokens
            sent.pop("max_tokens", None)
            sent["max_completion_tokens"] = max_tokens
        else:  # this model has no json mode either
            sent.pop("response_format", None)
        try:
            data, dt = post(sent, timeout)
        except RuntimeError as e:
            msg = str(e)
            if attempt < 2 and ("max_tokens" in msg or "max_completion_tokens" in msg or "response_format" in msg
                                or "json_object" in msg or "'json'" in msg):
                continue
            raise
        choice = data["choices"][0]
        text = choice["message"].get("content") or ""
        if not text and choice.get("finish_reason") == "length":
            raise RuntimeError("vision API hit the output length limit before answering")
        return text, dt
    raise RuntimeError("vision API did not answer")


def ask(model, prompt, images=(), **kw):
    return chat(model, images, [{"role": "user", "content": prompt}], **kw)


def models(timeout=30):
    cfg = config()
    req = urllib.request.Request(cfg["base_url"] + "/models", headers={"Authorization": "Bearer " + cfg["api_key"]})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return [m["id"] for m in json.loads(r.read())["data"]]


def main():
    c = sys.argv[1] if len(sys.argv) > 1 else "test"
    try:
        if c == "models":
            for m in models():
                print(m)
        elif c == "test":
            img = sys.argv[2] if len(sys.argv) > 2 else None
            prompt = "Reply with a JSON object {\"ok\": true, \"what\": \"<one short sentence about the image>\"}." if img \
                else "Reply with the JSON object {\"ok\": true}."
            text, dt = ask(None, prompt, [img] if img else [])
            print("%.1fs %s" % (dt, text))
        else:
            sys.exit(__doc__)
    except RuntimeError as e:
        print("error: %s" % e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
