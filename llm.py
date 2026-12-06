"""Tiny client for any OpenAI-compatible chat completions API (OpenRouter, Ollama, OpenAI, ...)."""
import os
import time

import requests
from dotenv import load_dotenv


class ConfigError(Exception):
    pass


def load_config(provider="env"):
    """provider 'env': read LLM_BASE_URL / LLM_MODEL / LLM_API_KEY.
    provider 'ollama': shortcut for a local Ollama server (no key needed)."""
    load_dotenv()
    if provider == "ollama":
        return {
            "base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
            "model": os.getenv("OLLAMA_MODEL", "llama3:8b"),
            "api_key": "ollama",
        }
    cfg = {
        "base_url": os.getenv("LLM_BASE_URL", "").strip(),
        "model": os.getenv("LLM_MODEL", "").strip(),
        "api_key": os.getenv("LLM_API_KEY", "").strip(),
    }
    missing = [name for name, key in (("LLM_BASE_URL", "base_url"), ("LLM_MODEL", "model")) if not cfg[key]]
    if missing:
        raise ConfigError(f"Missing {', '.join(missing)}. Set them in .env, or use --offline / --provider ollama.")
    return cfg


def chat(cfg, messages, timeout=180, retries=3):
    """Send messages, return the reply text. Retries on rate limits, server errors and timeouts."""
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {cfg['api_key'] or 'none'}", "Content-Type": "application/json"}
    body = {"model": cfg["model"], "messages": messages, "temperature": 0}
    last_error = None
    for attempt in range(retries):
        try:
            r = requests.post(url, headers=headers, json=body, timeout=timeout)
            if r.status_code in (429, 500, 502, 503, 504):
                last_error = f"HTTP {r.status_code}"
            else:
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"] or ""
        except (requests.Timeout, requests.ConnectionError) as e:
            last_error = type(e).__name__
        time.sleep(2 ** attempt)
    raise RuntimeError(f"LLM call failed after {retries} attempts: {last_error}")
