"""Make a module harder to read without changing its behavior (refactoring task).

Two behavior-preserving transformations:
  1. Local variables inside each function are renamed to short opaque names
     (v0, v1, ...). Parameters, globals, attributes and anything visible
     outside the function are left alone, so the public API is unchanged.
  2. The module is re-emitted with `ast.unparse`, which drops comments and
     normalizes formatting into long, dense lines.

Functions that call locals(), vars(), eval() or exec(), or that share a local
name with a nested function or class, are skipped, since renaming could change
what they do.
"""
from __future__ import annotations

import ast
import builtins

UNSAFE_CALLS = {"locals", "vars", "eval", "exec", "globals"}


def _bound_names(fn: ast.AST) -> set[str]:
    """Names bound inside fn's own scope (not nested functions/classes)."""
    names: set[str] = set()

    def visit(node, top):
        for child in ast.iter_child_nodes(node):
            if not top and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child is not fn:
                names.add(child.name)  # nested def binds its name locally
                continue
            if isinstance(child, ast.Lambda):
                continue
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                names.add(child.id)
            elif isinstance(child, ast.ExceptHandler) and child.name:
                names.add(child.name)
            visit(child, False)

    visit(fn, True)
    return names


def _params(fn) -> set[str]:
    a = fn.args
    ps = [*a.posonlyargs, *a.args, *a.kwonlyargs]
    if a.vararg:
        ps.append(a.vararg)
    if a.kwarg:
        ps.append(a.kwarg)
    return {p.arg for p in ps}


def _declared_global(fn) -> set[str]:
    out = set()
    for n in ast.walk(fn):
        if isinstance(n, (ast.Global, ast.Nonlocal)):
            out.update(n.names)
    return out


def _nested_scopes(fn):
    for n in ast.walk(fn):
        if n is not fn and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            yield n


class _Renamer(ast.NodeTransformer):
    def __init__(self, mapping):
        self.mapping = mapping

    def visit_Name(self, node):
        if node.id in self.mapping:
            node.id = self.mapping[node.id]
        return node

    def visit_ExceptHandler(self, node):
        if node.name in self.mapping:
            node.name = self.mapping[node.name]
        self.generic_visit(node)
        return node


def _rename_function(fn, used: set[str], protected: set[str]) -> int:
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in UNSAFE_CALLS:
            return 0
        if isinstance(n, ast.Match):
            return 0
    local = _bound_names(fn) - _params(fn) - _declared_global(fn) - protected
    # names of nested defs/classes are referenced by name; keep them
    local -= {n.name for n in _nested_scopes(fn) if hasattr(n, "name")}
    # a name re-bound or used as a parameter in a nested scope could shadow; skip those
    for inner in _nested_scopes(fn):
        inner_bound = _bound_names(inner) if not isinstance(inner, ast.Lambda) else set()
        if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            inner_bound |= _params(inner)
        local -= inner_bound
    local = {n for n in local if not n.startswith("__")}
    if not local:
        return 0
    mapping, i = {}, 0
    for name in sorted(local):
        while f"v{i}" in used or hasattr(builtins, f"v{i}"):
            i += 1
        mapping[name] = f"v{i}"
        used.add(f"v{i}")
        i += 1
    # rename in the body (nested scopes see the same closure variables)
    for stmt in fn.body:
        _Renamer(mapping).visit(stmt)
    return len(mapping)


def messify(source: str) -> tuple[str, int]:
    """Return (messy_source, number_of_renamed_locals)."""
    tree = ast.parse(source)
    all_names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    all_names |= {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
    all_names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    # Names bound at module level or provided by builtins are never renamed:
    # a comprehension variable can share a name with a global used elsewhere
    # in the same function.
    protected = set(dir(builtins))
    def module_stores(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                protected.add(child.name)
                continue  # do not descend into other scopes
            if isinstance(child, ast.Lambda):
                continue
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                protected.add(child.id)
            module_stores(child)

    module_stores(tree)
    for n in ast.walk(tree):  # imports anywhere (try/except blocks, functions)
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                protected.add((a.asname or a.name).split(".")[0])
    used = set(all_names)  # shared, so every new name is unique in the module
    total = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            total += _rename_function(node, used, protected)
    out = ast.unparse(tree)
    ast.parse(out)
    return out + "\n", total
