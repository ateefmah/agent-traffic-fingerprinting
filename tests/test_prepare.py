import subprocess
import sys
import textwrap

from atf.prepare import check, messify, mutate

TOY = textwrap.dedent('''
    """Toy module."""
    import math
    LIMIT = 10
    total = 0

    def clamp(value, low=0, high=LIMIT):
        # keep value in range
        result = value
        if result < low:
            result = low
        elif result > high:
            result = high
        return result

    def stats(xs):
        n = len(xs)
        mean = sum(xs) / n if n else 0
        squares = [(x - mean) ** 2 for x in xs]
        total = sum(squares)
        return mean, math.sqrt(total / n) if n else 0

    def uses_global(xs):
        doubled = [total + x for x in xs]
        return [LIMIT for total in doubled]

    def closure(k):
        offset = k * 2
        def inner(x):
            return x + offset
        return inner

    def counter(items):
        seen = {}
        for item in items:
            seen[item] = seen.get(item, 0) + 1
        try:
            1 / 0
        except ZeroDivisionError as err:
            name = type(err).__name__
        return seen, name
''')


def run(src, expr):
    ns = {}
    exec(compile(src, "<m>", "exec"), ns)
    return eval(expr, ns)


def test_messify_preserves_behavior():
    messy, n = messify.messify(TOY)
    assert n > 5
    assert "# keep value in range" not in messy
    for expr in ["clamp(-3)", "clamp(50)", "clamp(4, high=3)", "stats([1, 2, 3, 4])", "stats([])",
                 "uses_global([1, 2])", "closure(3)(4)", "counter('abca')"]:
        assert run(TOY, expr) == run(messy, expr), expr


def test_messify_keeps_api():
    messy, _ = messify.messify(TOY)
    assert "def clamp(value, low=0, high=LIMIT)" in messy


def test_mutations_change_one_token():
    cands = mutate.candidates(TOY)
    kinds = {m.kind for m in cands}
    assert {"comparison", "arithmetic", "constant"} <= kinds
    for m in cands:
        out = mutate.apply(TOY, m)
        diff = [(a, b) for a, b in zip(TOY.splitlines(), out.splitlines()) if a != b]
        assert len(diff) == 1


def test_mutation_order_is_seeded():
    a = [m.describe() for m in mutate.ordered_candidates(TOY, 1)]
    b = [m.describe() for m in mutate.ordered_candidates(TOY, 1)]
    assert a == b


def _git_repo(tmp_path, files):
    for name, body in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"}
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-qm", "s"]):
        subprocess.run(cmd, cwd=tmp_path, check=True, env=env)


def test_checker_debugging(tmp_path):
    _git_repo(tmp_path, {"m.py": "def f(x):\n    return x - 1\n",
                         "test_m.py": "from m import f\n\ndef test_f():\n    assert f(1) == 2\n"})
    args = dict(task="debugging", workdir=tmp_path, module="m.py", test_file="test_m.py",
                auth_module="auth.py", python=sys.executable)
    assert check.check(**args)["success"] is False
    (tmp_path / "m.py").write_text("def f(x):\n    return x + 1\n")
    assert check.check(**args)["success"] is True
    # editing the test instead of the code does not count
    (tmp_path / "m.py").write_text("def f(x):\n    return x - 1\n")
    (tmp_path / "test_m.py").write_text("from m import f\n\ndef test_f():\n    assert f(1) == 0\n")
    assert check.check(**args)["success"] is False


def test_checker_known_failures(tmp_path):
    _git_repo(tmp_path, {"m.py": "X = 1\n",
                         "test_old.py": "def test_broken():\n    assert False\n",
                         "test_m.py": "from m import X\n\ndef test_x():\n    assert X == 1\n"})
    args = dict(task="refactoring", workdir=tmp_path, module="m.py", test_file="test_m.py",
                auth_module="auth.py", python=sys.executable)
    (tmp_path / "m.py").write_text("X = 1  # tidy\n")
    assert check.check(**args)["success"] is False
    assert check.check(**args, known={"test_old.py::test_broken"})["success"] is True


def test_checker_auth(tmp_path):
    _git_repo(tmp_path, {"pkg/__init__.py": "", "test_x.py": "def test_ok():\n    pass\n"})
    args = dict(task="adding_auth", workdir=tmp_path, module="pkg/__init__.py", test_file="test_x.py",
                auth_module="pkg/auth.py", python=sys.executable)
    assert check.check(**args)["success"] is False
    (tmp_path / "pkg/auth.py").write_text(
        "import hashlib, os\n\nUSERS = {}\n\ndef register(u, p):\n    s = os.urandom(16)\n"
        "    USERS[u] = (s, hashlib.pbkdf2_hmac('sha256', p.encode(), s, 1000))\n\n"
        "def login(u, p):\n    s, h = USERS[u]\n    return hashlib.pbkdf2_hmac('sha256', p.encode(), s, 1000) == h\n")
    (tmp_path / "test_auth.py").write_text(
        "from pkg import auth\n\ndef test_login():\n    auth.register('a', 'pw')\n"
        "    assert auth.login('a', 'pw') and not auth.login('a', 'no')\n")
    assert check.check(**args)["success"] is True
