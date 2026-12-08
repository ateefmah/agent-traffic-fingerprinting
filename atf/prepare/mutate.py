"""Plant a single-operator bug in a Python module (for the debugging task).

Each candidate mutation changes exactly one operator or constant in the
source text, so the diff is one token and the rest of the file is untouched.
`prepare` tries candidates in a seeded random order and keeps the first one
that makes the target test file fail.
"""
from __future__ import annotations

import ast
import random
from dataclasses import dataclass

COMPARE_SWAPS = {
    ast.Lt: ("<", "<="), ast.LtE: ("<=", "<"), ast.Gt: (">", ">="), ast.GtE: (">=", ">"),
    ast.Eq: ("==", "!="), ast.NotEq: ("!=", "=="),
}
BINOP_SWAPS = {
    ast.Add: ("+", "-"), ast.Sub: ("-", "+"), ast.Mult: ("*", "//"), ast.FloorDiv: ("//", "*"),
}
BOOL_SWAPS = {ast.And: ("and", "or"), ast.Or: ("or", "and")}


@dataclass
class Mutation:
    lineno: int
    col: int           # 0-based character offset within the line
    old: str
    new: str
    kind: str

    def describe(self) -> str:
        return f"line {self.lineno}: `{self.old}` -> `{self.new}` ({self.kind})"


def _line_offsets(source: str) -> list[int]:
    offsets, pos = [0], 0
    for line in source.splitlines(keepends=True):
        pos += len(line)
        offsets.append(pos)
    return offsets


def _find_between(source: str, offsets: list[int], a: ast.AST, b: ast.AST, token: str):
    """Locate `token` in the source text between the end of node a and the start of node b."""
    start = offsets[a.end_lineno - 1] + a.end_col_offset
    end = offsets[b.lineno - 1] + b.col_offset
    seg = source[start:end]
    # strip parentheses/whitespace; the operator must appear exactly once
    idx = seg.find(token)
    if idx < 0 or seg.find(token, idx + 1) >= 0:
        return None
    absolute = start + idx
    lineno = next(i for i, off in enumerate(offsets) if off > absolute)
    return lineno, absolute - offsets[lineno - 1]


def candidates(source: str) -> list[Mutation]:
    tree = ast.parse(source)
    offsets = _line_offsets(source)
    out: list[Mutation] = []
    docstring_nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstring_nodes.add(id(body[0].value))

    in_function = set()
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for n in ast.walk(fn):
                in_function.add(id(n))

    for node in ast.walk(tree):
        if id(node) not in in_function:
            continue  # only mutate code that runs inside functions
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE_SWAPS:
            old, new = COMPARE_SWAPS[type(node.ops[0])]
            loc = _find_between(source, offsets, node.left, node.comparators[0], old)
            # make sure "<" isn't actually the start of "<=" etc.
            if loc:
                line = source.splitlines()[loc[0] - 1]
                after = line[loc[1] + len(old): loc[1] + len(old) + 1]
                if after in "=<>" and after != "":
                    loc = None
            if loc:
                out.append(Mutation(loc[0], loc[1], old, new, "comparison"))
        elif isinstance(node, ast.BinOp) and type(node.op) in BINOP_SWAPS:
            old, new = BINOP_SWAPS[type(node.op)]
            loc = _find_between(source, offsets, node.left, node.right, old)
            if loc:
                line = source.splitlines()[loc[0] - 1]
                nxt = line[loc[1] + len(old): loc[1] + len(old) + 1]
                if old in ("+", "-", "*") and nxt in ("=", "*", "/"):
                    loc = None
            if loc:
                out.append(Mutation(loc[0], loc[1], old, new, "arithmetic"))
        elif isinstance(node, ast.BoolOp) and len(node.values) == 2 and type(node.op) in BOOL_SWAPS:
            old, new = BOOL_SWAPS[type(node.op)]
            loc = _find_between(source, offsets, node.values[0], node.values[1], f" {old} ")
            if loc:
                out.append(Mutation(loc[0], loc[1] + 1, old, new, "boolean"))
        elif (
            isinstance(node, ast.Constant)
            and type(node.value) is int
            and node.value in (0, 1, 2)
            and id(node) not in docstring_nodes
            and node.end_col_offset - node.col_offset == 1
        ):
            out.append(Mutation(node.lineno, node.col_offset, str(node.value),
                                str(node.value + 1), "constant"))
    # de-duplicate by position
    seen, uniq = set(), []
    for m in out:
        if (m.lineno, m.col) not in seen:
            seen.add((m.lineno, m.col))
            uniq.append(m)
    return uniq


def apply(source: str, m: Mutation) -> str:
    lines = source.splitlines(keepends=True)
    line = lines[m.lineno - 1]
    assert line[m.col: m.col + len(m.old)] == m.old, (line, m)
    lines[m.lineno - 1] = line[: m.col] + m.new + line[m.col + len(m.old):]
    mutated = "".join(lines)
    ast.parse(mutated)  # must still be valid Python
    return mutated


def ordered_candidates(source: str, seed: int) -> list[Mutation]:
    cands = candidates(source)
    random.Random(seed).shuffle(cands)
    return cands
