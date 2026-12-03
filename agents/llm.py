"""Thin LLM client (standard library only) plus JSON helpers.

Why not an SDK: one fewer install and nothing hidden. Two providers:
  anthropic (default)  POST /v1/messages with the built in web_search tool
  openai               POST /v1/responses with the built in web_search tool

Env (in .env, never in the repo):
  LLM_API_KEY    the key for the provider you chose
  LLM_PROVIDER   anthropic (default) or openai
  LLM_MODEL      optional. Defaults: claude-haiku-4-5-20251001 for anthropic, gpt-6.2-sol for openai.

Tests replace `complete` with a stub, so no test touches the network.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from .db import ROOT, load_dotenv

API_URL = "https://api.openai.com/v1/responses"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MODEL = "gpt-6.2-sol"
DEFAULT_ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"
PROMPTS = ROOT / "prompts"


class LLMError(Exception):
    pass


def load_prompt(prompt_name: str, /, **values: str) -> str:
    """Read prompts/<name>.md and fill {{placeholders}}. Prompts live in files so they are versioned."""
    text = (PROMPTS / f"{prompt_name}.md").read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def call_openai(prompt: str, web_search: bool = False, timeout: int = 180) -> str:
    load_dotenv()
    key = os.environ.get("LLM_API_KEY", "").strip()
    if not key:
        raise LLMError("LLM_API_KEY is missing in .env. Add your OpenAI key, or set AGENT1_MODE=stub for the offline demo.")
    body = {"model": os.environ.get("LLM_MODEL", "").strip() or DEFAULT_MODEL, "input": prompt}
    if web_search:
        body["tools"] = [{"type": "web_search"}]
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")[:400]
        raise LLMError(f"OpenAI returned HTTP {err.code}: {detail}") from None
    except (urllib.error.URLError, TimeoutError) as err:
        raise LLMError(f"could not reach OpenAI: {err}") from None
    if data.get("error"):
        raise LLMError(f"OpenAI error: {data['error']}")
    parts = []
    for item in data.get("output", []):
        if item.get("type") == "message":
            parts += [c.get("text", "") for c in item.get("content", []) if c.get("type") == "output_text"]
    text = "".join(parts).strip()
    if not text:
        raise LLMError("OpenAI returned no text (status: %s)" % data.get("status"))
    return text


def call_anthropic(prompt: str, web_search: bool = False, timeout: int = 180) -> str:
    load_dotenv()
    key = os.environ.get("LLM_API_KEY", "").strip()
    if not key:
        raise LLMError("LLM_API_KEY is missing in .env. Add your Anthropic key, or set AGENT1_MODE=stub for the offline demo.")
    body = {"model": os.environ.get("LLM_MODEL", "").strip() or DEFAULT_ANTHROPIC_MODEL, "max_tokens": 4096,
            "messages": [{"role": "user", "content": prompt}]}
    if web_search:
        body["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]
    headers = {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
    parts: list[str] = []
    for _ in range(4):  # a long search turn can pause; send it back unchanged to continue
        req = urllib.request.Request(ANTHROPIC_URL, data=json.dumps(body).encode("utf-8"), method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", errors="replace")[:400]
            hint = " Ask the admin of your Anthropic organization to enable web search in the Console." \
                if err.code == 400 and "web search" in detail.lower() else ""
            raise LLMError(f"Anthropic returned HTTP {err.code}: {detail}{hint}") from None
        except (urllib.error.URLError, TimeoutError) as err:
            raise LLMError(f"could not reach Anthropic: {err}") from None
        content = data.get("content") or []
        parts += [b.get("text", "") for b in content if b.get("type") == "text"]
        if data.get("stop_reason") != "pause_turn":
            break
        body["messages"] = body["messages"][:1] + [{"role": "assistant", "content": content}]
        parts = []
    text = "".join(parts).strip()
    if not text:
        raise LLMError("Anthropic returned no text (stop reason: %s)" % data.get("stop_reason"))
    return text


def call_llm(prompt: str, web_search: bool = False, timeout: int = 180) -> str:
    load_dotenv()
    provider = os.environ.get("LLM_PROVIDER", "anthropic").strip().lower()
    if provider == "openai":
        return call_openai(prompt, web_search, timeout)
    if provider == "anthropic":
        return call_anthropic(prompt, web_search, timeout)
    raise LLMError(f"LLM_PROVIDER must be anthropic or openai, got '{provider}'")


complete = call_llm  # tests replace this


def extract_json(text: str) -> dict:
    """Pull the first JSON object out of a reply, even if the model wrapped it in prose or a code fence."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in the reply")
    value = json.loads(text[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError("the reply is not a JSON object")
    return value


def ask_json(prompt: str, web_search: bool = False) -> dict:
    """Ask, parse, and retry once if the reply was not valid JSON. Fails loudly after that."""
    reply = complete(prompt, web_search=web_search)
    try:
        return extract_json(reply)
    except ValueError as first:
        retry = (prompt + "\n\nYour last reply could not be read as JSON (" + str(first) +
                 "). Reply again with ONLY the JSON object and nothing else.")
        reply = complete(retry, web_search=web_search)
        try:
            return extract_json(reply)
        except ValueError as second:
            raise LLMError(f"the model did not return valid JSON twice: {second}") from None
