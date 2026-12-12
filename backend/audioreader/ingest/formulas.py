import asyncio
import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from backend.audioreader.ingest import chemistry
from backend.audioreader.ingest.align import INLINE_MATH_RE, strip_formula
from backend.audioreader.ingest.config_data import load_table

DEFAULT_API_VERSION = "2024-10-21"
_CONCURRENCY = 8
SYSTEM_PROMPT = (
    "You convert mathematical formulas into spoken English for a text-to-speech engine. "
    "Output only the spoken words, in plain prose: no LaTeX, no symbols, no markdown, no digits "
    "that could be ambiguous (write numbers as they are said). Be unambiguous: say 'open "
    "parenthesis' / 'close parenthesis' only when grouping would otherwise be unclear."
)

# --------------------------------------------------------------------------- rule-based speaker

_LATEX = load_table("latex")
GREEK: dict[str, str] = _LATEX["greek"]
SYMBOLS: dict[str, str] = _LATEX["symbols"]
COMMANDS: dict[str, str] = _LATEX["commands"]
POWERS: dict[str, str] = _LATEX["powers"]
DIACRITIC_WORDS: dict[str, str] = _LATEX["diacritics"]
ORDINAL_SKIP = frozenset(_LATEX["skipped_commands"])


class _Parser:
    def __init__(self, s: str) -> None:
        self.s, self.i = s, 0

    def eof(self) -> bool:
        return self.i >= len(self.s)

    def group(self) -> str:
        """One argument: a {...} group or a single token."""
        while not self.eof() and self.s[self.i] == " ":
            self.i += 1
        if self.eof():
            return ""
        if self.s[self.i] == "{":
            depth, j = 0, self.i
            while j < len(self.s):
                depth += {"{": 1, "}": -1}.get(self.s[j], 0)
                j += 1
                if depth == 0:
                    break
            inner = self.s[self.i + 1 : j - 1]
            self.i = j
            return speak_latex(inner)
        if self.s[self.i] == "\\":
            return self.command()
        ch = self.s[self.i]
        self.i += 1
        return SYMBOLS.get(ch, ch)

    def raw_group(self) -> str:
        while not self.eof() and self.s[self.i] == " ":
            self.i += 1
        if not self.eof() and self.s[self.i] == "{":
            depth, j = 0, self.i
            while j < len(self.s):
                depth += {"{": 1, "}": -1}.get(self.s[j], 0)
                j += 1
                if depth == 0:
                    break
            raw = self.s[self.i + 1 : j - 1]
            self.i = j
            return raw
        return ""

    def command(self) -> str:
        m = re.compile(r"\\([A-Za-z]+|.)").match(self.s, self.i)
        if not m:
            self.i += 1
            return ""
        name = m.group(1)
        self.i = m.end()
        if name == "frac" or name == "dfrac":
            a, b = self.group(), self.group()
            return f"{a} over {b}"
        if name == "sqrt":
            if self.s[self.i : self.i + 1] == "[":
                j = self.s.index("]", self.i)
                n = speak_latex(self.s[self.i + 1 : j])
                self.i = j + 1
                return f"the {n} root of {self.group()}"
            return f"square root of {self.group()}"
        if name == "binom":
            upper, lower = self.group(), self.group()
            return f"{upper} choose {lower}"
        if name == "pmod":
            return f"mod {self.group()}"
        if name in ("overset", "underset"):
            self.group()  # the decoration above or below the base is dropped
            return self.group()
        if name in DIACRITIC_WORDS:
            return f"{self.group()} {DIACRITIC_WORDS[name]}"
        if name in ORDINAL_SKIP:
            return self.group()
        if name in GREEK:
            return GREEK[name]
        if name in COMMANDS:
            return COMMANDS[name]
        if name in ("{", "}"):
            return ""
        return name

    def run(self) -> list[str]:
        out: list[str] = []
        while not self.eof():
            ch = self.s[self.i]
            if ch.isspace() or ch in "{}":
                self.i += 1
            elif ch == "\\":
                out.append(self.command())
            elif ch in "^_":
                self.i += 1
                arg = self.group()
                if ch == "^":
                    out.append(POWERS.get(arg, f"to the power {arg}"))
                else:
                    out.append(f"sub {arg}")
            elif ch.isdigit() or (
                ch == "." and self.s[self.i + 1 : self.i + 2].isdigit()
            ):
                m = re.compile(r"\d+(?:\.\d+)?").match(self.s, self.i)
                assert m
                out.append(m.group(0))
                self.i = m.end()
            elif ch.isalpha() and ch.isascii():
                m = re.compile(r"[A-Za-z]+").match(self.s, self.i)
                assert m
                word = m.group(0)
                self.i = m.end()
                out.append(word)
            else:
                out.append(SYMBOLS.get(ch, ch))
                self.i += 1
        return out


_PLAIN_TEXT_FORBIDDEN_RE = re.compile(r"[\\^_{}$]")
_PLACEHOLDER_ALPHABET = "abcdefghijklmnopqrstuvwxyz"


def _placeholder(index: int) -> str:
    """Letters-only token the parser leaves alone (digits and hyphens would be split)."""
    first, second = divmod(index, len(_PLACEHOLDER_ALPHABET))
    return f"qxchem{_PLACEHOLDER_ALPHABET[first % 26]}{_PLACEHOLDER_ALPHABET[second]}"


def _speak_with_chemistry(formula: str) -> str:
    """Chemistry is spoken by name before the math parser can spell it letter by letter.

    Plain text (no LaTeX markup) that contains chemistry skips the parser, so list commas stay
    pauses; otherwise each chemical word is shielded by a placeholder and restored afterwards.
    """
    words = formula.split()
    spoken_words = chemistry.speak_chemical_words(words)
    if spoken_words == words:
        parts = [part for part in _Parser(formula).run() if part]
        return " ".join(" ".join(parts).split())
    if not _PLAIN_TEXT_FORBIDDEN_RE.search(formula):
        return " ".join(spoken_words)
    restore: dict[str, str] = {}
    shielded = []
    for word, spoken in zip(words, spoken_words, strict=True):
        if spoken == word:
            shielded.append(word)
            continue
        placeholder = _placeholder(len(restore))
        restore[placeholder] = spoken
        shielded.append(placeholder)
    parts = [part for part in _Parser(" ".join(shielded)).run() if part]
    text = " ".join(" ".join(parts).split())
    for placeholder, spoken in restore.items():
        text = text.replace(placeholder, spoken)
    return text


def speak_latex(latex: str) -> str:
    """Deterministic spoken English for LaTeX or plain-text formulas."""
    s = strip_formula(latex).replace("\\\\", " ")
    return _speak_with_chemistry(s)


# --------------------------------------------------------------------------- Azure client


DEFAULT_AI_MODEL = "gpt-6-luna-2026-09-22"  # same default as llm/settings.py


@dataclass(frozen=True)
class AzureConfig:
    endpoint: str
    api_key: str
    deployment: str
    api_version: str = DEFAULT_API_VERSION

    def __repr__(self) -> str:  # never leak the key
        return (
            f"AzureConfig(endpoint={self.endpoint!r}, deployment={self.deployment!r})"
        )


def azure_config_from_env(env: dict[str, str] | None = None) -> AzureConfig | None:
    """Formula-speech LLM: ``AZURE_OPENAI_*``, else the project-wide ``AI_API_*`` settings."""
    e = os.environ if env is None else env

    def value(*names: str) -> str:
        return next((e[n].strip() for n in names if e.get(n, "").strip()), "")

    endpoint = value("AZURE_OPENAI_ENDPOINT", "AI_API_URL")
    key = value("AZURE_OPENAI_API_KEY", "AI_API_KEY")
    dep = value("AZURE_OPENAI_DEPLOYMENT", "AI_MODEL_NAME")
    if endpoint and key and not dep and "AZURE_OPENAI_ENDPOINT" not in e:
        dep = DEFAULT_AI_MODEL  # AI_API_* without a model name: the project default
    if not (endpoint and key and dep):
        return None
    return AzureConfig(
        endpoint,
        key,
        dep,
        value("AZURE_OPENAI_API_VERSION", "AI_API_VERSION") or DEFAULT_API_VERSION,
    )


class _FormulaSpeaker(Protocol):
    async def speak(self, latex: str) -> str: ...


class AzureFormulaSpeaker:
    """``openai.AsyncAzureOpenAI`` chat completion; the package is imported lazily."""

    def __init__(self, cfg: AzureConfig, client: Any | None = None) -> None:
        self.cfg = cfg
        if client is None:
            # lazy: optional uv group
            from openai import AsyncAzureOpenAI

            client = AsyncAzureOpenAI(
                azure_endpoint=cfg.endpoint,
                api_key=cfg.api_key,
                api_version=cfg.api_version,
                timeout=60.0,
                max_retries=2,
            )
        self.client = client

    async def speak(self, latex: str) -> str:
        resp = await self.client.chat.completions.create(
            model=self.cfg.deployment,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": latex},
            ],
            temperature=0,
            max_tokens=400,
        )
        return (resp.choices[0].message.content or "").strip()

    async def aclose(self) -> None:
        close = getattr(self.client, "close", None)
        if close:
            await close()


class FormulaCache:
    """Spoken forms the LLM already produced, kept across documents and runs.

    One JSON line per formula in a single file; the key covers the model, the system prompt and the
    LaTeX, so changing either starts afresh. Only valid LLM answers are stored.
    """

    def __init__(self, path: Path, model: str) -> None:
        self.path = path
        self._prefix = hashlib.sha256(
            f"{model}\0{SYSTEM_PROMPT}\0".encode()
        ).hexdigest()[:16]
        self._entries: dict[str, str] = {}
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                entry = json.loads(line)
                self._entries[entry["k"]] = entry["v"]
            except (ValueError, KeyError, TypeError):
                continue  # a line cut short by a killed worker

    def _key(self, latex: str) -> str:
        return f"{self._prefix}:{hashlib.sha256(latex.encode()).hexdigest()}"

    def get(self, latex: str) -> str | None:
        return self._entries.get(self._key(latex))

    def put(self, latex: str, spoken: str) -> None:
        key = self._key(latex)
        if self._entries.get(key) == spoken:
            return
        self._entries[key] = spoken
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"k": key, "v": spoken}, ensure_ascii=False) + "\n")

    def __len__(self) -> int:
        return len(self._entries)


# --------------------------------------------------------------------------- orchestration


@dataclass
class FormulaStats:
    total: int = 0
    azure: int = 0
    rule_based: int = 0
    failures: int = 0
    cached: int = 0  # of `azure`: answers taken from the cache instead of a new request
    configured: bool = False

    def as_meta(self) -> dict[str, Any]:
        if not self.configured:
            source = "rule_based_stub"
        elif self.rule_based:
            source = "mixed" if self.azure else "rule_based_fallback"
        else:
            source = "azure"
        return {
            "source": source,
            "total": self.total,
            "azure": self.azure,
            "rule_based": self.rule_based,
            "failures": self.failures,
            "cached": self.cached,
        }


def _valid_speech(s: str) -> bool:
    return bool(s.strip()) and "\\" not in s and "$" not in s


async def translate_formulas(
    latexes: list[str],
    speaker: _FormulaSpeaker | None,
    concurrency: int = _CONCURRENCY,
    on_progress: Callable[[int, int], None] | None = None,
    cache: FormulaCache | None = None,
) -> tuple[list[str], FormulaStats]:
    """Spoken text for each formula (same order). Per-item failure falls back to rules.

    Each distinct formula is spoken once; answers come from ``cache`` when it has them.
    """
    stats = FormulaStats(total=len(latexes), configured=speaker is not None)
    unique = list(dict.fromkeys(latexes))
    outcomes: dict[
        str, tuple[str, str]
    ] = {}  # latex -> (spoken, "cache" | "llm" | "rules")
    sem = asyncio.Semaphore(max(1, concurrency))

    async def translate(latex: str) -> None:
        spoken, source = "", "rules"
        if speaker is not None:
            cached = cache.get(latex) if cache is not None else None
            if cached is not None:
                spoken, source = cached, "cache"
            else:
                async with sem:
                    try:
                        spoken = (await speaker.speak(latex)).strip()
                    except Exception:  # noqa: BLE001 - never log content; count and fall back
                        stats.failures += 1
                if _valid_speech(spoken):
                    source = "llm"
                    if cache is not None:
                        cache.put(latex, spoken)
        if source == "rules":
            spoken = speak_latex(latex)
        outcomes[latex] = (spoken, source)
        if on_progress:
            on_progress(len(outcomes), len(unique))

    await asyncio.gather(*(translate(latex) for latex in unique))
    for latex in latexes:
        source = outcomes[latex][1]
        if source == "rules":
            stats.rule_based += 1
        else:
            stats.azure += 1
            stats.cached += source == "cache"
    return [outcomes[latex][0] for latex in latexes], stats


def apply_formulas(
    drafts: list[list[dict[str, Any]]],
    speaker: _FormulaSpeaker | None,
    concurrency: int = _CONCURRENCY,
    on_progress: Callable[[int, int], None] | None = None,
    cache: FormulaCache | None = None,
) -> FormulaStats:
    """Fill ``spoken_text`` of formula drafts and replace inline math in text drafts."""
    jobs: list[tuple[dict[str, Any], str | None]] = []  # (draft, span or None)
    latexes: list[str] = []
    for page in drafts:
        for d in page:
            if d["type"] == "formula":
                jobs.append((d, None))
                latexes.append(d.get("latex") or d["text"])
            elif d["type"] in ("text", "header"):
                for span in INLINE_MATH_RE.findall(d["spoken_text"]):
                    jobs.append((d, span))
                    latexes.append(strip_formula(span))
    results, stats = asyncio.run(
        translate_formulas(latexes, speaker, concurrency, on_progress, cache)
    )
    for (d, span), spoken in zip(jobs, results, strict=True):
        if span is None:
            d["spoken_text"] = spoken
        else:
            d["spoken_text"] = d["spoken_text"].replace(span, spoken, 1)
            d["words"] = []
    return stats
