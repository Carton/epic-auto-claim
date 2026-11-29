#!/usr/bin/env python3
"""Minimal client for the GLM vision API (stdlib only), used to read hCaptcha puzzles.

  glm.py MODEL PROMPT IMAGE [IMAGE …]        one question about one or more images
  glm.py --models                           list model ids the key can use

  chat(model, images, messages, thinking=False) is the library form used by the solver.

The key is read from the glm tool's config (never printed).
"""
import base64
import json
import sys
import time
import urllib.error
import urllib.request

CONFIG = "~/.config/glm/config.yaml"
ENDPOINT = "/api/coding/paas/v4/chat/completions"


def credentials():
    cfg = json.load(open(CONFIG))
    return cfg["base_url"].rstrip("/"), cfg["api_key"]


def post(path, body, timeout):
    base, key = credentials()
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read()), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:600], time.time() - t0


def chat(model, images, messages, thinking=False, timeout=90, max_tokens=2000, json_mode=True):
    """Send a conversation; `images` (file paths) go in front of the first message. Returns (text, seconds)."""
    msgs = [dict(m, content=list(m["content"]) if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}])
            for m in messages]
    if images:
        msgs[0]["content"] = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(open(p, "rb").read()).decode()}}
                              for p in images] + msgs[0]["content"]
    body = {"model": model, "messages": msgs, "max_tokens": max_tokens, "thinking": {"type": "enabled" if thinking else "disabled"}}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    status, data, dt = post(ENDPOINT, body, timeout)
    if status != 200:
        raise RuntimeError("GLM HTTP %s: %s" % (status, data))
    return data["choices"][0]["message"]["content"], dt


def ask(model, prompt, images=(), **kw):
    return chat(model, images, [{"role": "user", "content": prompt}], **kw)


def models(timeout=20):
    base, key = credentials()
    req = urllib.request.Request(base + "/api/paas/v4/models", headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return "HTTP %s: %s" % (e.code, e.read().decode(errors="replace")[:300])


def main():
    if sys.argv[1] == "--models":
        print(json.dumps(models(), ensure_ascii=False, indent=1)[:3000])
        return
    model, prompt, images = sys.argv[1], sys.argv[2], sys.argv[3:]
    try:
        text, dt = ask(model, prompt, images)
    except RuntimeError as e:
        print("error: %s" % e, file=sys.stderr)
        sys.exit(1)
    print("%.1fs %s" % (dt, text))


if __name__ == "__main__":
    main()
