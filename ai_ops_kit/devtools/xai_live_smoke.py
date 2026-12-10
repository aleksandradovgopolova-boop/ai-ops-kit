#!/usr/bin/env python3
"""Минимальный живой smoke xAI (openai-compatible) для квалификации после #1701.

Не входит в PR CI: требует XAI_API_KEY и сеть. Запись отчёта — opt-in (--record).

Использование:
  python3 -m ai_ops_kit.devtools.xai_live_smoke
  python3 -m ai_ops_kit.devtools.xai_live_smoke --model grok-4-fast --record /path/report.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from ai_ops_kit.providers import provider_calls

PKG = next((_p for _p in Path(__file__).resolve().parents if (_p / "VERSION").is_file()),
           Path(__file__).resolve().parents[2])

DEFAULT_PROMPT = "Ответь одним словом: ping"
EXIT_NO_KEY = 2


def _kit_version() -> str:
    try:
        return (PKG / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"


def run_smoke(*, model: str | None, prompt: str) -> dict:
    if not os.environ.get("XAI_API_KEY", "").strip():
        return {"status": "skipped", "reason": "XAI_API_KEY не задан"}
    provider = provider_calls.make_provider("xai", model=model)
    shape = getattr(provider, "shape", {}) or {}
    m = shape.get("model") or model or provider_calls.OPENAI_COMPATIBLE_VENDORS["xai"]["default_model"]
    t0 = time.monotonic()
    text = provider(prompt)
    latency_ms = int((time.monotonic() - t0) * 1000)
    preview = (text or "").strip().replace("\n", " ")[:120]
    return {
        "status": "ok" if preview else "empty_response",
        "provider": "xai",
        "model": m,
        "prompt": prompt,
        "response_preview": preview,
        "latency_ms": latency_ms,
        "shape_mode": shape.get("mode"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Живой smoke xAI (grok) для квалификации кита")
    ap.add_argument("--model", default=None, help="модель (по умолчанию grok-4-fast из реестра)")
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--record", type=Path, help="записать JSON-отчёт (без ключей)")
    ap.add_argument("--json", action="store_true", help="печать отчёта в stdout")
    args = ap.parse_args(argv)

    body = run_smoke(model=args.model, prompt=args.prompt)
    body["schema"] = "xai-live-smoke/1"
    body["kit_version"] = _kit_version()
    body["recorded_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    if body.get("status") == "skipped":
        print(body["reason"], file=sys.stderr)
        return EXIT_NO_KEY

    if args.json or not args.record:
        print(json.dumps(body, ensure_ascii=False, indent=2))
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if not args.json:
            print(f"записано: {args.record}")

    if body.get("status") != "ok":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())