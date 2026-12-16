"""Translate literal browser helper calls to data. Never evaluate model source."""

from __future__ import annotations

import ast
import math
from typing import NamedTuple
from urllib.parse import urlsplit


class Action(NamedTuple):
    name: str
    args: list
    # None for a bare action, otherwise the literals printed before its result.
    prefix: list | None


_NAVIGATION = {"new_tab", "goto_url"}
_READS = {"document.title", "document.body.innerText", "location.href"}
_INVALID = "Use only the listed browser helpers with literal arguments. Host code and arbitrary scripts are unavailable."


def _literal(node: ast.expr):
    negative = False
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        negative = True
        node = node.operand
    if not isinstance(node, ast.Constant):
        raise ValueError(_INVALID)
    value = node.value
    if isinstance(value, str) and not negative:
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise ValueError(_INVALID) from exc
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(_INVALID)
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(_INVALID)
    return -value if negative else value


def _call(node: ast.expr) -> tuple[str, list[ast.expr]]:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        return node.func.id, node.args
    raise ValueError(_INVALID)


def _validate(name, args):
    if not args and name in {"new_tab", "page_info", "wait_for_load", "capture_screenshot", "ensure_real_tab"}:
        return
    if name in _NAVIGATION and len(args) == 1 and isinstance(args[0], str):
        url = args[0]
        if url == "about:blank":
            return
        parsed = urlsplit(url)
        if (parsed.scheme in {"http", "https"} and parsed.hostname and parsed.username is None
                and "\\" not in url and not any(c.isspace() or ord(c) < 32 for c in url)):
            return
        raise ValueError("Navigation requires an absolute HTTP or HTTPS URL without embedded credentials.")
    if name == "js" and len(args) == 1 and args[0] in _READS:
        return
    if name == "fill_input" and len(args) == 2 and all(isinstance(arg, str) for arg in args):
        return
    if name in {"click", "text", "wait_for_element"} and len(args) == 1 and isinstance(args[0], str):
        return
    if (name == "click_at_xy" and len(args) == 2) or (name == "scroll" and len(args) == 3):
        if all(isinstance(arg, (int, float)) and abs(arg) <= 1_000_000 for arg in args):
            return
    raise ValueError(_INVALID)


def parse_actions(code: str) -> list[Action]:
    if len(code) > 65536:
        raise ValueError("Split large browser steps into smaller batches.")
    try:
        body = ast.parse(code).body
    except (SyntaxError, RecursionError, UnicodeError) as exc:
        raise ValueError(_INVALID) from exc
    if not 1 <= len(body) <= 100:
        raise ValueError("Supply between 1 and 100 browser actions.")
    actions = []
    for stmt in body:
        if not isinstance(stmt, ast.Expr):
            raise ValueError(_INVALID)
        name, params = _call(stmt.value)
        prefix = None
        if name == "print" and params and isinstance(params[-1], ast.Call):
            prefix = [_literal(arg) for arg in params[:-1]]
            name, params = _call(params[-1])
        args = [_literal(arg) for arg in params]
        if name != "print":
            _validate(name, args)
        actions.append(Action(name, args, prefix))
    return actions


def navigation_urls(actions: list[Action]) -> list[str]:
    return [a.args[0] for a in actions if a.name in _NAVIGATION and a.args and a.args[0] != "about:blank"]
