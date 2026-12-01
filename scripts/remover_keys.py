"""Troca keys literais no codigo por leitura de variavel de ambiente.

  sk-ant-...        -> os.environ["ANTHROPIC_API_KEY"]
  AIza...           -> os.environ["GEMINI_API_KEY"]
  "<hex 40+>"       -> os.environ["DRS_API_KEY"]
  "eyJ...JWT"       -> os.environ["DRS_JWT"]   (JWT de convidado antigo)
  .md               -> placeholder "<variavel de ambiente X>"

Padrao: DRY-RUN. Use --apply para gravar (backup em _temp/keys_bak/).
Depois de gravar, compila cada .py alterado (py_compile) para detectar quebra.

    python scripts/remover_keys.py
    python scripts/remover_keys.py --apply
"""
from __future__ import annotations

import ast
import os
import py_compile
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".venv", ".venv_old", "venv", "data", "_temp", "Temp", "docs", "drs_test_out", ".git", "output"}
EXTS = {".py", ".md"}

PATTERNS = [  # (regex do literal COM aspas, variavel)
    (re.compile(r"""(["'])(sk-ant-[A-Za-z0-9_-]{10,})\1"""), "ANTHROPIC_API_KEY"),
    (re.compile(r"""(["'])(AIza[0-9A-Za-z_-]{20,})\1"""), "GEMINI_API_KEY"),
    (re.compile(r"""(["'])(eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_.-]{10,})\1"""), "DRS_JWT"),
    (re.compile(r"""(["'])([0-9a-fA-F]{40,})\1"""), "DRS_API_KEY"),
]
# em .md a key pode estar sem aspas
MD_PATTERNS = [(re.compile(p.pattern.replace(r"""(["'])""", r"""(`?)""").replace(r"\1", r"\1")), v)
               for p, v in PATTERNS]


def mask(s: str) -> str:
    return s[:6] + "..." + s[-4:] if len(s) > 12 else "***"


def ensure_import_os(src: str) -> str:
    if re.search(r"^\s*import\s+os\b|^\s*import\s+.*\bos\b|^\s*from\s+os\b", src, re.M):
        return src
    lines = src.splitlines(keepends=True)
    insert_at = 0
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(src)
        for node in tree.body:
            is_doc = isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant) \
                and isinstance(node.value.value, str)
            is_future = isinstance(node, ast.ImportFrom) and node.module == "__future__"
            if (is_doc and node is tree.body[0]) or is_future:
                insert_at = node.end_lineno
            else:
                break
    except SyntaxError:
        while insert_at < len(lines) and lines[insert_at].startswith("#"):
            insert_at += 1
    lines.insert(insert_at, "import os\n")
    return "".join(lines)


def iter_files():
    for p in ROOT.rglob("*"):
        if p.is_file() and p.suffix in EXTS and not (set(p.relative_to(ROOT).parts[:-1]) & SKIP_DIRS):
            yield p


def main(apply: bool) -> int:
    print(f"{'APPLY' if apply else 'DRY-RUN'} | raiz {ROOT}\n")
    vars_needed: dict[str, set[str]] = {}
    changed = []
    for path in iter_files():
        rel = path.relative_to(ROOT)
        try:
            src = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            print(f"  PULADO (nao e UTF-8, revisar a mao): {rel}")
            continue
        new = src
        hits = []
        pats = PATTERNS if path.suffix == ".py" else MD_PATTERNS
        for rx, var in pats:
            def sub(m, var=var):
                hits.append((var, m.group(2), src.count("\n", 0, m.start()) + 1))
                if path.suffix != ".py":
                    return f"<variavel de ambiente {var}>"
                # JWT de convidado e opcional/expirado: .get evita quebrar o import
                return f'os.environ.get("{var}", "")' if var == "DRS_JWT" else f'os.environ["{var}"]'
            new = rx.sub(sub, new)
        if not hits:
            continue
        for var, val, line in hits:
            vars_needed.setdefault(var, set()).add(val)
            print(f"  {rel}:{line}  {mask(val)} -> {var}")
        if path.suffix == ".py":
            new = ensure_import_os(new)
        changed.append((path, new))

    print("\nVariaveis de ambiente necessarias:")
    for var, vals in sorted(vars_needed.items()):
        env = os.environ.get(var)
        status = "definida" if env else "NAO DEFINIDA"
        same = any(env == v for v in vals) if env else False
        extra = " (igual a do codigo)" if same else (" (diferente da do codigo)" if env else "")
        print(f"  {var}: {status}{extra} | {len(vals)} valor(es) distinto(s) no codigo")
    if "ANTHROPIC_API_KEY" in vars_needed and not os.environ.get("ANTHROPIC_API_KEY"):
        print("  !! defina ANTHROPIC_API_KEY no Windows antes de usar gerar_artigo.py")

    if not apply:
        print(f"\n{len(changed)} arquivo(s) seriam alterados. Rode com --apply.")
        return 0

    bak_root = ROOT / "_temp" / "keys_bak"
    errors = 0
    for path, new in changed:
        bak = bak_root / path.relative_to(ROOT)
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, bak)
        path.write_text(new, encoding="utf-8")
        if path.suffix == ".py":
            try:
                py_compile.compile(str(path), doraise=True)
            except py_compile.PyCompileError as exc:
                errors += 1
                print(f"  ERRO de sintaxe em {path.relative_to(ROOT)}: {exc.msg}")
    print(f"\n{len(changed)} arquivo(s) gravados, backup em {bak_root.relative_to(ROOT)}. Erros de compilacao: {errors}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main("--apply" in sys.argv))
