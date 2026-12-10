"""Tiny client for any OpenAI-compatible chat API (OpenRouter, Ollama, OpenAI, ...)."""

import os
import time

import requests
from dotenv import load_dotenv


class ConfigError(Exception):
    """Raised when required LLM settings are missing from .env."""


def load_config(provider="env"):
    """Load LLM settings for either 'env' (from .env) or 'ollama' (local server)."""
    load_dotenv()

    if provider == "ollama":
        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").strip()
        model = os.getenv("OLLAMA_MODEL", "llama3:8b").strip()
        return {
            "base_url": base_url,
            "model": model,
            "api_key": "ollama",
        }

    base_url = os.getenv("LLM_BASE_URL", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()
    api_key = os.getenv("LLM_API_KEY", "").strip()

    missing = []
    if not base_url:
        missing.append("LLM_BASE_URL")
    if not model:
        missing.append("LLM_MODEL")

    if missing:
        missing_text = ", ".join(missing)
        raise ConfigError(
            f"Missing {missing_text}. Set them in .env, or use --offline / --provider ollama."
        )

    return {
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
    }


def chat(cfg, messages, timeout=180, retries=3):
    """Send chat messages to the model API and return the reply text."""
    url = cfg["base_url"].rstrip("/") + "/chat/completions"

    api_key = cfg["api_key"]
    if not api_key:
        api_key = "none"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": 0,
    }

    last_error = None
    retry_statuses = (429, 500, 502, 503, 504)

    for attempt in range(retries):
        try:
            response = requests.post(url, headers=headers, json=body, timeout=timeout)
            if response.status_code in retry_statuses:
                last_error = f"HTTP {response.status_code}"
            else:
                response.raise_for_status()
                data = response.json()
                reply = data["choices"][0]["message"]["content"]
                if reply is None:
                    return ""
                return reply
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = type(exc).__name__

        # Wait longer after each failed attempt (1s, 2s, 4s...)
        wait_seconds = 2 ** attempt
        time.sleep(wait_seconds)

    raise RuntimeError(f"LLM call failed after {retries} attempts: {last_error}")
