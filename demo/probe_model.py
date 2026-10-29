"""Verify configuration, or opt in to a non-sensitive live model smoke test."""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import getproxies

from chat import validate_answer
from llm import ChatError, ModelClient, ModelConfig


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--diagnose", action="store_true")
    args = parser.parse_args()
    try:
        config = ModelConfig.load(Path(__file__).resolve().parent / ".env")
        print(f"Configured provider: {config.provider}; model: {config.model}; credentials loaded server-side (not displayed).", flush=True)
        if args.diagnose:
            print(f"API hostname: {urlsplit(config.base_url).hostname}", flush=True)
            for scheme, value in getproxies().items():
                if scheme == "no":
                    continue
                parsed = urlsplit(value if "://" in value else "http://" + value)
                print(f"Detected {scheme} proxy: {parsed.hostname}:{parsed.port or 'default'} (credentials omitted)", flush=True)
        if not args.live:
            return
        context = {
            "case_id": "synthetic-smoke-test",
            "changes": [], "documents": [], "required_document_ids": [],
            "coverage": [], "sources": [], "missing_references": [],
        }
        started = time.monotonic()
        answer = ModelClient(config).complete(context, [], "Hello. Briefly explain what you can help with. No documents are supplied.")
        validate_answer(answer, context)
        print(f"Live model smoke test passed in {time.monotonic() - started:.1f}s. Structured JSON accepted.", flush=True)
        print(answer["summary"], flush=True)
    except ChatError as error:
        print(f"Model verification failed: {error}", flush=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
