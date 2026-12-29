"""Map an evidence folder to NBA/NAAC criteria and report gaps."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

CRITERIA_FILE = Path(__file__).with_name("criteria.json")
SKIP_FILES = {"thumbs.db", "desktop.ini"}
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
CONTENT_SUFFIXES = {".txt", ".md", ".csv", ".docx", ".pdf"}


@lru_cache(maxsize=4)
def load_criteria(path: str | None = None) -> dict[str, Any]:
    p = Path(path) if path else CRITERIA_FILE
    return json.loads(p.read_text(encoding="utf-8"))


def list_frameworks(criteria_path: str | None = None) -> dict[str, str]:
    data = load_criteria(criteria_path)["frameworks"]
    return {key: fw["title"] for key, fw in data.items()}


def get_framework(name: str, criteria_path: str | None = None) -> dict[str, Any]:
    data = load_criteria(criteria_path)["frameworks"]
    if name not in data:
        raise ValueError(f"Unknown framework '{name}'. Available: {', '.join(data)}")
    return data[name]


def _normalise(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "


def _with_plural(text: str) -> str:
    """Regex for a keyword that also accepts its plural (patent/patents, laboratory/laboratories)."""
    if re.search(r"[^aeiou]y$", text):
        return re.escape(text[:-1]) + "(?:y|ies)"
    if re.search(r"(?:s|x|z|ch|sh)$", text):
        return re.escape(text) + "(?:es)?"
    return re.escape(text) + "s?"


def _is_evidence(path: Path, root: Path) -> bool:
    if path.name.startswith("~$") or path.name.lower() in SKIP_FILES:  # Office lock files, OS clutter
        return False
    return path.is_file() and not any(
        part in SKIP_DIRS or part.startswith(".") for part in path.relative_to(root).parts
    )


def _keyword_patterns(keywords: list[str]) -> list[tuple[str, re.Pattern[str]]]:
    pats = []
    for kw in keywords:
        norm = _normalise(kw).strip()
        if norm:
            pats.append((kw, re.compile(r"(?<![a-z0-9])" + _with_plural(norm) + r"(?![a-z0-9])")))
    return pats


def _read_snippet(path: Path, limit: int = 3000) -> tuple[str, str | None]:
    """The start of a document's text, and why it could not be read (None if it was)."""
    try:
        text = _extract_text(path, limit)
    except ImportError:
        return "", 'reader not installed; run: pip install "accreditation-mcp[documents]"'
    except Exception as exc:
        return "", f"could not be opened ({type(exc).__name__}); it may be damaged or password-protected"
    if not text.strip():
        return "", "no text found; it may be empty or a scanned image"
    return text, None


def _extract_text(path: Path, limit: int) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        import docx  # python-docx, optional

        doc = docx.Document(str(path))
        out = []
        total = 0
        for para in doc.paragraphs:
            out.append(para.text)
            total += len(para.text)
            if total > limit:
                break
        return "\n".join(out)[:limit]
    if suffix == ".pdf":
        from pypdf import PdfReader  # optional

        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages[:2])[:limit]
    return path.read_text(encoding="utf-8", errors="ignore")[:limit]


def map_evidence(
    folder: str | Path,
    framework: str,
    read_contents: bool = False,
    max_files_listed: int = 40,
    criteria_path: str | None = None,
) -> dict[str, Any]:
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"Evidence folder not found: {root}")
    fw = get_framework(framework, criteria_path)
    compiled = [(c, _keyword_patterns(c.get("keywords", []))) for c in fw["criteria"]]

    files = [p for p in root.rglob("*") if _is_evidence(p, root)]

    by_criterion: dict[str, list[dict[str, Any]]] = {c["id"]: [] for c in fw["criteria"]}
    unmatched: list[str] = []
    unread: list[dict[str, str]] = []

    for f in sorted(files):
        rel = f.relative_to(root).as_posix()
        haystack = _normalise(rel)
        if read_contents and f.suffix.lower() in CONTENT_SUFFIXES:
            text, problem = _read_snippet(f)
            haystack += _normalise(text)
            if problem:
                unread.append({"file": rel, "reason": problem})
        hit_any = False
        for crit, pats in compiled:
            hits = [kw for kw, pat in pats if pat.search(haystack)]
            # A criterion-number folder such as "Criterion 3", "Criterion_03" or "C3" also counts.
            if re.search(rf"(?<![a-z0-9])(criterion|criteria|c)\s?0*{re.escape(crit['id'])}(?![0-9])", haystack):
                hits.append(f"criterion {crit['id']} folder")
            if hits:
                hit_any = True
                by_criterion[crit["id"]].append({"file": rel, "matched": hits})
        if not hit_any:
            unmatched.append(rel)

    criteria_out = []
    for crit in fw["criteria"]:
        matched = by_criterion[crit["id"]]
        criteria_out.append(
            {
                "id": crit["id"],
                "name": crit["name"],
                **({"marks": crit["marks"]} if "marks" in crit else {}),
                "files_found": len(matched),
                "files": matched[:max_files_listed],
                "truncated": len(matched) > max_files_listed,
            }
        )

    return {
        "framework": framework,
        "framework_title": fw["title"],
        "folder": str(root),
        "total_files": len(files),
        "criteria": criteria_out,
        "criteria_with_no_evidence": [f"{c['id']}. {c['name']}" for c in criteria_out if c["files_found"] == 0],
        "unmatched_files": unmatched[:max_files_listed],
        "unmatched_count": len(unmatched),
        **(
            {"unread_files": unread[:max_files_listed], "unread_count": len(unread)} if read_contents else {}
        ),
        "method_note": "Matching uses file/folder names"
        + (" and the start of each document's text" if read_contents else "")
        + (f". {len(unread)} document(s) could not be read and were matched by name only" if unread else "")
        + ". A match means a file looks relevant, not that the metric is satisfied.",
    }
