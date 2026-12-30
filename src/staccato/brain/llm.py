"""Talk to a language model: one small client for every provider Staccato supports.

Ollama (local), NVIDIA's hosted NIM endpoints (build.nvidia.com), Groq, Gemini and
OpenRouter all accept the same OpenAI-style chat request, so a single client covers them
all, using the standard library plus certifi's list of trusted certificates (some
Python installs, such as python.org's, have none of their own). The model is named
"provider/model" in config.yaml, for example `ollama/qwen3.5:9b` or
`nvidia/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`. Hosted providers read their API
key from the environment or from a `.env` file (which git ignores).

The plan's JSON Schema goes with every request, and the provider constrains the output
to it, so the reply always has the right shape. Whether it is right musically is the
verifiers' job.
"""

import json
import os
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import certifi

from staccato import trace


@dataclass(frozen=True)
class Provider:
    base_url: str
    key_env: str | None  # environment variable holding the API key; None = no key


PROVIDERS = {
    "ollama": Provider("http://localhost:11434/v1", None),
    "nvidia": Provider("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"),
    "groq": Provider("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "gemini": Provider("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "openrouter": Provider("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
}


# Tokens Nvidia-hosted reasoning models may think for, by reasoning_effort.
THINKING_BUDGET = {"low": 2048, "medium": 8192, "high": 16384}


@dataclass(frozen=True)
class Completion:
    text: str
    tokens_in: int
    tokens_out: int


class ChatModel(Protocol):
    name: str

    def complete(self, messages: list[dict], schema: dict) -> Completion:
        """Send the conversation; the reply must follow the JSON Schema."""


def tls_context() -> ssl.SSLContext:
    """Verify hosted providers against certifi's certificates, so HTTPS works even on a
    Python that ships without any."""
    return ssl.create_default_context(cafile=certifi.where())


def read_env_file(path: Path = Path(".env")) -> dict[str, str]:
    """KEY=value lines from a .env file, if there is one. Comments and blanks skipped."""
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip("'\"")
    return values


def no_think(messages: list[dict]) -> list[dict]:
    """The conversation with /no_think at the end of its system prompt (one is added if
    there is none), which is how Nemotron models are told not to reason first."""
    if messages and messages[0]["role"] == "system":
        first = {**messages[0], "content": f"{messages[0]['content']}\n/no_think"}
        return [first, *messages[1:]]
    return [{"role": "system", "content": "/no_think"}, *messages]


class OpenAICompatible:
    """A chat model behind an OpenAI-style /chat/completions endpoint."""

    def __init__(
        self,
        name: str,
        temperature: float = 0.7,
        reasoning_effort: str | None = "none",
        timeout_s: float = 300,
        env_file: Path = Path(".env"),
    ):
        provider_name, _, model = name.partition("/")
        if provider_name not in PROVIDERS or not model:
            raise ValueError(
                f"model '{name}' should be provider/model, with provider one of "
                f"{', '.join(PROVIDERS)} (for example ollama/qwen3.5:9b)"
            )
        self.name = name
        self.provider = provider_name
        self.model = model
        self.base_url = PROVIDERS[provider_name].base_url
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.timeout_s = timeout_s
        self.api_key = None
        key_env = PROVIDERS[provider_name].key_env
        if key_env:
            self.api_key = os.environ.get(key_env) or read_env_file(env_file).get(key_env)
            if not self.api_key:
                raise RuntimeError(
                    f"{provider_name} needs an API key: put {key_env}=... in .env "
                    "(git ignores it) or set it in your environment"
                )

    def body(self, messages: list[dict], schema: dict) -> dict:
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "SongPlan", "schema": schema, "strict": True},
            },
        }
        if self.provider == "nvidia":
            # Reasoning is switched on or off through the chat template (Nemotron 3
            # models), with a token budget for how long it may think; Nemotron Nano 9B v2
            # also wants a /no_think line in its system prompt to switch it off.
            if self.reasoning_effort == "none":
                body["chat_template_kwargs"] = {"enable_thinking": False}
                if "nemotron-nano-9b-v2" in self.model:
                    body["messages"] = no_think(messages)
            elif self.reasoning_effort:
                body["chat_template_kwargs"] = {"enable_thinking": True}
                body["reasoning_budget"] = THINKING_BUDGET[self.reasoning_effort]
        elif self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        return body

    def complete(self, messages: list[dict], schema: dict) -> Completion:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(self.body(messages, schema)).encode(),
            headers=headers,
        )
        with trace.span("llm", self.name, messages) as s:
            completion = self._send(request)
            s.output = completion.text
            s.tokens_in, s.tokens_out = completion.tokens_in, completion.tokens_out
        return completion

    def _send(self, request: urllib.request.Request) -> Completion:
        try:
            context = tls_context() if self.base_url.startswith("https") else None
            with urllib.request.urlopen(
                request, timeout=self.timeout_s, context=context
            ) as response:
                data = json.load(response)
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:500]
            raise RuntimeError(f"{self.name} refused the request ({e.code}): {detail}") from e
        except urllib.error.URLError as e:
            hint = " Is Ollama running? (brew services start ollama)"
            raise RuntimeError(
                f"could not reach {self.base_url}: {e.reason}."
                + (hint if self.provider == "ollama" else "")
            ) from e
        except TimeoutError as e:
            raise RuntimeError(f"{self.name} took longer than {self.timeout_s:g}s") from e
        usage = data.get("usage") or {}
        return Completion(
            text=data["choices"][0]["message"].get("content") or "",
            tokens_in=usage.get("prompt_tokens", 0),
            tokens_out=usage.get("completion_tokens", 0),
        )
