"""Structured content-level guards for command approval detection.

Provides independent, token- and Unicode-category-based matchers for:
- Uploading secrets or credential files through ``curl`` / ``wget`` body flags.
- Piping credential files into a ``curl`` / ``wget`` upload stage.
- Invisible or bidirectional Unicode format controls (CVE-2021-42574 et al.).
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import unicodedata

_SHORT_UPLOAD_FLAGS: frozenset[str] = frozenset({"d", "F", "T"})
_LONG_UPLOAD_FLAGS: frozenset[str] = frozenset({
    "--data",
    "--data-binary",
    "--data-raw",
    "--data-urlencode",
    "--data-ascii",
    "--form",
    "--form-string",
    "--upload-file",
    "--json",
    "--post-data",
    "--post-file",
    "--body-data",
    "--body-file",
})

_SECRET_VAR_KEYWORDS: tuple[str, ...] = (
    "key",
    "token",
    "secret",
    "passwd",
    "password",
    "credential",
)

_SENSITIVE_KEY_BASENAMES: frozenset[str] = frozenset({
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
})

_SENSITIVE_HOME_FILES: frozenset[str] = frozenset({
    ".netrc",
    ".pgpass",
    ".npmrc",
    ".pypirc",
    ".aws/credentials",
    ".git-credentials",
    ".config/gh/hosts.yml",
    ".docker/config.json",
    ".kube/config",
})

_SENSITIVE_SYSTEM_PATHS: frozenset[str] = frozenset({
    "/etc/shadow",
    "/etc/passwd",
    "/private/etc/shadow",
    "/private/etc/passwd",
})

_HOME_PREFIXES: tuple[str, ...] = (
    "~/",
    "$home/",
    "${home}/",
)

_FORK_HOME_PREFIXES: tuple[str, ...] = (
    "~/.hermes/",
    "~/.hgnull/",
    "$home/.hermes/",
    "$home/.hgnull/",
    "${home}/.hermes/",
    "${home}/.hgnull/",
    "$hermes_home/",
    "${hermes_home}/",
    "$hgnull_home/",
    "${hgnull_home}/",
)

_WRAPPER_LAUNCHERS: frozenset[str] = frozenset({
    "env",
    "sudo",
    "doas",
    "command",
    "exec",
    "nohup",
    "nice",
    "timeout",
    "time",
    "xargs",
    "watch",
    "ssh",
    "su",
    "docker",
    "podman",
    "kubectl",
    "script",
    "eval",
    "sh",
    "bash",
    "zsh",
    "dash",
    "ksh",
    "fish",
    "ash",
})

_MAX_RECURSION_DEPTH = 3


@dataclass(frozen=True)
class _SpanMatch:
    """Minimal match object compatible with ``re.Match`` truthiness and ``.start()``/``.end()``."""

    _start: int
    _end: int

    def start(self) -> int:
        return self._start

    def end(self) -> int:
        return self._end


def _is_emoji_codepoint(ch: str) -> bool:
    cp = ord(ch)
    return (0x1F000 <= cp <= 0x1FAFF) or (0x2600 <= cp <= 0x27BF)


class InvisibleUnicodeMatcher:
    """Detect invisible or bidirectional Unicode format controls (``unicodedata.category == 'Cf'``).

    Zero-width joiners (``U+200D``) that bind two emoji code points (optionally separated by
    ``U+FE0F`` variation selector-16) are permitted so ordinary emoji sequences pass cleanly.
    """

    def search(self, text: str) -> _SpanMatch | None:
        if text.isascii():
            return None
        length = len(text)
        for idx, ch in enumerate(text):
            if unicodedata.category(ch) != "Cf":
                continue
            if ch == "\u200d":
                if 0 < idx < length - 1:
                    prev_ch = text[idx - 1]
                    next_ch = text[idx + 1]
                    if (prev_ch == "\ufe0f" or _is_emoji_codepoint(prev_ch)) and _is_emoji_codepoint(next_ch):
                        continue
            return _SpanMatch(idx, idx + 1)
        return None


def _split_statements_and_pipes(text: str) -> list[list[list[str]]]:
    """Tokenize *text* into ``statements -> pipe_stages -> words`` without dropping quotes."""
    statements: list[list[list[str]]] = []
    current_pipe: list[list[str]] = []
    current_words: list[str] = []
    buf: list[str] = []

    def flush_word() -> None:
        if buf:
            current_words.append("".join(buf))
            buf.clear()

    def flush_stage() -> None:
        flush_word()
        if current_words:
            current_pipe.append(list(current_words))
            current_words.clear()

    def flush_statement() -> None:
        flush_stage()
        if current_pipe:
            statements.append(list(current_pipe))
            current_pipe.clear()

    i = 0
    n = len(text)
    in_single = False
    in_double = False
    in_backtick = False
    paren_depth = 0

    while i < n:
        ch = text[i]

        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue

        if ch == "\\" and i + 1 < n:
            buf.append(ch)
            buf.append(text[i + 1])
            i += 2
            continue

        if in_double:
            buf.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue

        if in_backtick:
            buf.append(ch)
            if ch == "`":
                in_backtick = False
            i += 1
            continue

        if ch == "$" and i + 1 < n and text[i + 1] == "(":
            buf.append("$(")
            paren_depth += 1
            i += 2
            continue

        if paren_depth > 0:
            buf.append(ch)
            if ch == "(":
                paren_depth += 1
            elif ch == ")":
                paren_depth -= 1
            elif ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            i += 1
            continue

        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue
        if ch == "`":
            in_backtick = True
            buf.append(ch)
            i += 1
            continue

        if ch in ";\n\r":
            flush_statement()
            i += 1
            continue

        if ch == "&":
            if i + 1 < n and text[i + 1] == "&":
                flush_statement()
                i += 2
                continue
            # Keep redirections like 2>&1 or &>out intact.
            if buf and buf[-1] in "<>":
                buf.append(ch)
                i += 1
                continue
            if i + 1 < n and text[i + 1] == ">":
                buf.append(ch)
                i += 1
                continue
            flush_statement()
            i += 1
            continue

        if ch == "|":
            if i + 1 < n and text[i + 1] == "|":
                flush_statement()
                i += 2
                continue
            flush_stage()
            i += 1
            continue

        if ch.isspace():
            flush_word()
            i += 1
            continue

        buf.append(ch)
        i += 1

    flush_statement()
    return statements


def _strip_outer_quotes(word: str) -> str:
    if len(word) >= 2 and word[0] == word[-1] and word[0] in ("'", '"'):
        return word[1:-1]
    return word


def _is_env_assignment(word: str) -> bool:
    if "=" not in word or word.startswith("-"):
        return False
    name, _ = word.split("=", 1)
    return bool(name) and (name[0].isalpha() or name[0] == "_") and all(c.isalnum() or c == "_" for c in name)


def _is_redirection_token(word: str) -> tuple[bool, bool]:
    """Return ``(is_redirect, consumes_next_word)`` for shell redirection operators."""
    stripped = word.lstrip("0123456789")
    if not stripped or stripped[0] not in "<>":
        return False, False
    if stripped in ("<", ">", ">>", "<>", ">|", "&>", "&>>", "<<<", "<<", "<<-"):
        return True, True
    return True, False


def _program_basename(word: str) -> str:
    cleaned = _strip_outer_quotes(word).replace("\\", "/")
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    return cleaned.strip("'\"").lower().removesuffix(".exe")


def _word_targets_curl_or_wget(word: str) -> bool:
    """True when *word* names ``curl``/``wget`` or an unresolved expansion/glob that may resolve to one."""
    base = _program_basename(word)
    if base in ("curl", "wget"):
        return True
    if any(ch in base for ch in "*?["):
        if any(fnmatch.fnmatchcase(tool, base) for tool in ("curl", "wget", "curl.exe", "wget.exe")):
            return True
    unquoted = word.lstrip("'\"")
    if unquoted.startswith(("$", "`")):
        return True
    if not unquoted.startswith("-") and not _is_env_assignment(word) and ("$" in word or "`" in word):
        return True
    return False


def _has_secret_env_var(raw_token: str) -> bool:
    """True when *raw_token* expands a shell variable whose name suggests a secret/credential."""
    in_single = False
    in_double = False
    i = 0
    n = len(raw_token)
    while i < n:
        ch = raw_token[i]
        if ch == "\\" and not in_single and i + 1 < n:
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if ch == "$" and not in_single:
            j = i + 1
            if j < n and raw_token[j] == "{":
                j += 1
            start = j
            while j < n and (raw_token[j].isalnum() or raw_token[j] == "_"):
                j += 1
            var_name = raw_token[start:j].lower()
            if var_name and any(kw in var_name for kw in _SECRET_VAR_KEYWORDS):
                return True
            i = max(j, i + 1)
            continue
        i += 1
    return False


def _candidate_fragments(raw_token: str) -> list[str]:
    """Extract plausible file-path fragments from a flag value or shell word."""
    fragments: list[str] = []
    cur: list[str] = []
    for ch in raw_token:
        if ch in " \t\n\r'\"=@(),;<>`":
            if cur:
                fragments.append("".join(cur))
                cur.clear()
        else:
            cur.append(ch)
    if cur:
        fragments.append("".join(cur))
    return fragments


def _is_secret_path(fragment: str) -> bool:
    """True when a single normalized path fragment points to a known secret/credential file."""
    if not fragment:
        return False
    norm = fragment.replace("\\", "/").lower()
    if norm in _SENSITIVE_SYSTEM_PATHS:
        return True

    # ~/.hermes/.env, ~/.hgnull/.env, $HGNULL_HOME/profiles/<p>/.env, .op.env
    for prefix in _FORK_HOME_PREFIXES:
        if norm.startswith(prefix):
            tail = norm[len(prefix):]
            if tail.startswith("profiles/") and "/" in tail[len("profiles/"):]:
                tail = tail.split("/", 2)[2]
            if tail in (".env", ".op.env"):
                return True

    # Home-relative credential files and ~/.ssh/*
    for prefix in _HOME_PREFIXES:
        if norm.startswith(prefix):
            rel = norm[len(prefix):]
            if rel == ".ssh" or rel.startswith(".ssh/"):
                return True
            if rel in _SENSITIVE_HOME_FILES:
                return True

    # Private key filenames anywhere in a path (e.g. ~/.ssh/id_rsa, ./keys/id_ed25519)
    basename = norm.rsplit("/", 1)[-1]
    if basename in _SENSITIVE_KEY_BASENAMES:
        return True

    # Project .env or .env.<suffix> (never .environment)
    if basename == ".env" or (basename.startswith(".env.") and len(basename) > 5):
        return True

    return False


def _has_secret_file_ref(raw_token: str) -> bool:
    return any(_is_secret_path(frag) for frag in _candidate_fragments(raw_token))


def _parse_upload_flag(token: str) -> tuple[bool, str | None]:
    """Inspect a single CLI argument token.

    Returns ``(is_upload_flag, inline_value_or_None)``. When ``inline_value`` is ``None``,
    the upload value is expected in the following argument token.
    """
    if not token.startswith("-") or token == "-":
        return False, None

    if token.startswith("--"):
        if "=" in token:
            flag, value = token.split("=", 1)
            return (flag.lower() in _LONG_UPLOAD_FLAGS), value
        return (token.lower() in _LONG_UPLOAD_FLAGS), None

    # Short option cluster (case-sensitive: -d, -F, -T upload; -D dumps headers, -f fails).
    body = token[1:]
    for idx, ch in enumerate(body):
        if ch in _SHORT_UPLOAD_FLAGS:
            rest = body[idx + 1 :]
            if not rest:
                return True, None
            if rest.startswith("="):
                return True, rest[1:]
            # Attached value (e.g. -d@.env, -d"k=$KEY", -Ffile=@.env)
            return True, rest
        if not ch.isalpha():
            break
    return False, None


def _stage_has_upload_flag(words: list[str]) -> bool:
    for word in words:
        is_flag, _ = _parse_upload_flag(word)
        if is_flag:
            return True
    return False


def _stage_uploads_secret(words: list[str], depth: int = 0) -> bool:
    """Return True when a single simple command invokes curl/wget to upload a secret."""
    if not words:
        return False

    # Skip leading env assignments and redirections to reach the command word.
    idx = 0
    while idx < len(words):
        word = words[idx]
        if _is_env_assignment(word):
            idx += 1
            continue
        is_redir, takes_next = _is_redirection_token(word)
        if is_redir:
            idx += 2 if takes_next else 1
            continue
        break

    if idx >= len(words):
        return False

    cmd_word = words[idx]
    cmd_base = _program_basename(cmd_word)

    upload_args_start: int | None = None
    if _word_targets_curl_or_wget(cmd_word):
        upload_args_start = idx + 1
    elif cmd_base in _WRAPPER_LAUNCHERS:
        # Inspect quoted subcommands passed to wrappers/shells (eval, ssh, bash -c, docker exec, su -c, script -qc).
        if depth < _MAX_RECURSION_DEPTH:
            for arg in words[idx + 1 :]:
                inner = _strip_outer_quotes(arg)
                if inner != arg and any(ch.isspace() for ch in inner):
                    if _text_uploads_secret(inner, depth + 1):
                        return True
        # Walk past wrapper flags/redirections/host args to see if a positional token runs curl/wget.
        scan = idx + 1
        while scan < len(words):
            tok = words[scan]
            is_redir, takes_next = _is_redirection_token(tok)
            if is_redir:
                scan += 2 if takes_next else 1
                continue
            if tok.startswith("-") or _is_env_assignment(tok):
                scan += 1
                continue
            if _word_targets_curl_or_wget(tok):
                upload_args_start = scan + 1
                break
            scan += 1
    else:
        return False

    if upload_args_start is None:
        return False

    pos = upload_args_start
    while pos < len(words):
        is_flag, inline_val = _parse_upload_flag(words[pos])
        if is_flag:
            if inline_val is not None:
                val = inline_val
            elif pos + 1 < len(words):
                val = words[pos + 1]
                pos += 1
            else:
                val = ""
            if val and (_has_secret_env_var(val) or _has_secret_file_ref(val)):
                return True
        pos += 1
    return False


def _text_uploads_secret(text: str, depth: int = 0) -> bool:
    for pipeline in _split_statements_and_pipes(text):
        for stage in pipeline:
            if _stage_uploads_secret(stage, depth):
                return True
    return False


class CredentialUploadMatcher:
    """Structured matcher for uploading secret env vars or credential files via ``curl``/``wget``."""

    def search(self, text: str) -> _SpanMatch | None:
        if _text_uploads_secret(text, depth=0):
            return _SpanMatch(0, len(text))
        return None


def _stage_invokes_curl_or_wget(words: list[str]) -> bool:
    idx = 0
    while idx < len(words):
        word = words[idx]
        if _is_env_assignment(word):
            idx += 1
            continue
        is_redir, takes_next = _is_redirection_token(word)
        if is_redir:
            idx += 2 if takes_next else 1
            continue
        break
    if idx >= len(words):
        return False
    if _word_targets_curl_or_wget(words[idx]):
        return True
    if _program_basename(words[idx]) in _WRAPPER_LAUNCHERS:
        return any(_word_targets_curl_or_wget(tok) for tok in words[idx + 1 :])
    return False


def _text_pipes_credential_to_upload(text: str, depth: int = 0) -> bool:
    for pipeline in _split_statements_and_pipes(text):
        if len(pipeline) >= 2:
            saw_secret_file = False
            for stage in pipeline:
                if saw_secret_file and _stage_invokes_curl_or_wget(stage) and _stage_has_upload_flag(stage):
                    return True
                if any(_has_secret_file_ref(word) for word in stage):
                    saw_secret_file = True
        if depth < _MAX_RECURSION_DEPTH:
            for stage in pipeline:
                for word in stage:
                    inner = _strip_outer_quotes(word)
                    if inner != word and "|" in inner:
                        if _text_pipes_credential_to_upload(inner, depth + 1):
                            return True
    return False


class PipeCredentialUploadMatcher:
    """Structured matcher for piping a credential file into a ``curl``/``wget`` upload stage."""

    def search(self, text: str) -> _SpanMatch | None:
        if "|" not in text:
            return None
        if _text_pipes_credential_to_upload(text, depth=0):
            return _SpanMatch(0, len(text))
        return None
