#!/usr/bin/env python3
"""Hunt public Git projects, maintain CSV state, clone, and statically audit."""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "vendor",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".cache",
}

README_NAMES = {"readme", "readme.md", "readme.rst", "readme.txt"}
LICENSE_NAMES = {"license", "license.md", "license.txt", "copying", "notice"}
PACKAGE_FILES = {
    "package.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "package-lock.json",
    "pyproject.toml",
    "requirements.txt",
    "poetry.lock",
    "go.mod",
    "Cargo.toml",
    "Gemfile",
    "composer.json",
    "pom.xml",
    "build.gradle",
}

SEARCHED_FIELDS = [
    "seen_at",
    "query",
    "full_name",
    "clone_url",
    "html_url",
    "description",
    "language",
    "stars",
    "forks",
    "pushed_at",
    "must_keywords",
    "matched_keywords",
    "decision",
    "reason",
]

REJECTED_FIELDS = [
    "rejected_at",
    "query",
    "full_name",
    "clone_url",
    "html_url",
    "reason",
    "score",
    "grade",
    "must_keywords",
    "details",
]

LANGUAGE_EXTENSIONS = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".rb": "Ruby",
    ".php": "PHP",
    ".cs": "C#",
    ".c": "C",
    ".h": "C/C++",
    ".cpp": "C++",
    ".cc": "C++",
    ".swift": "Swift",
    ".m": "Objective-C",
    ".scala": "Scala",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".dart": "Dart",
    ".lua": "Lua",
    ".r": "R",
}

SECRET_PATTERNS: Sequence[Tuple[str, re.Pattern[str]]] = (
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |DSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("password-assignment", re.compile(r"(?i)\b(password|passwd|pwd)\s*[:=]\s*['\"][^'\"\n]{8,}['\"]")),
)

DANGEROUS_SCRIPT_PATTERNS: Sequence[Tuple[str, re.Pattern[str], str]] = (
    ("network-pipe-shell", re.compile(r"(curl|wget)[^|;&]*(\||;)\s*(sh|bash)\b"), "high"),
    ("sudo-in-script", re.compile(r"\bsudo\b"), "medium"),
    ("destructive-rm", re.compile(r"\brm\s+-rf\s+(/|\$HOME|~|\*)"), "high"),
    ("chmod-recursive", re.compile(r"\bchmod\s+-R\s+777\b"), "medium"),
)

UNSAFE_CODE_PATTERNS: Sequence[Tuple[str, re.Pattern[str]]] = (
    ("javascript-eval", re.compile(r"\beval\s*\(")),
    ("node-child-process", re.compile(r"\bchild_process\b|\bexecSync\s*\(")),
    ("python-eval-exec", re.compile(r"\b(eval|exec)\s*\(")),
    ("shell-download-execute", re.compile(r"(curl|wget).{0,80}(sh|bash|python|node)")),
)


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False, sort_keys=True)
        handle.write("\n")


def stable_slug(value: str, fallback: str = "repo") -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-._")
    if len(slug) > 96:
        digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]
        slug = f"{slug[:80].strip('-._')}-{digest}"
    return slug or fallback


def normalize_keywords(keywords: Optional[Sequence[str]]) -> List[str]:
    if not keywords:
        return []
    normalized = []
    for keyword in keywords:
        value = keyword.strip().lower()
        if value and value not in normalized:
            normalized.append(value)
    return normalized


def item_key(item: Dict[str, Any]) -> str:
    raw = str(item.get("clone_url") or item.get("html_url") or item.get("full_name") or "").strip().lower()
    return raw


def queue_items(queue_data: Any) -> List[Dict[str, Any]]:
    if isinstance(queue_data, list):
        return [item for item in queue_data if isinstance(item, dict)]
    if isinstance(queue_data, dict) and isinstance(queue_data.get("items"), list):
        return [item for item in queue_data["items"] if isinstance(item, dict)]
    raise ValueError("Queue JSON must be a list or an object with an 'items' list.")


def normalize_github_item(item: Dict[str, Any]) -> Dict[str, Any]:
    license_info = item.get("license") or {}
    if not isinstance(license_info, dict):
        license_info = {}
    topics = item.get("topics") or []
    if not isinstance(topics, list):
        topics = []
    return {
        "full_name": item.get("full_name") or item.get("name") or "",
        "name": item.get("name") or "",
        "html_url": item.get("html_url") or "",
        "clone_url": item.get("clone_url") or item.get("html_url") or "",
        "ssh_url": item.get("ssh_url") or "",
        "description": item.get("description") or "",
        "language": item.get("language") or "",
        "topics": [str(topic) for topic in topics],
        "stargazers_count": int(item.get("stargazers_count") or 0),
        "forks_count": int(item.get("forks_count") or 0),
        "open_issues_count": int(item.get("open_issues_count") or 0),
        "pushed_at": item.get("pushed_at") or "",
        "updated_at": item.get("updated_at") or "",
        "default_branch": item.get("default_branch") or "",
        "license": license_info.get("spdx_id") or license_info.get("key") or "",
    }


def dedupe_items(items: Iterable[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    seen = set()
    output: List[Dict[str, Any]] = []
    for item in items:
        key = item_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        output.append(item)
        if len(output) >= limit:
            break
    return output


def alignment_text(item: Dict[str, Any]) -> str:
    fields = [
        item.get("full_name", ""),
        item.get("name", ""),
        item.get("description", ""),
        item.get("language", ""),
        item.get("html_url", ""),
        " ".join(item.get("topics", []) if isinstance(item.get("topics"), list) else []),
    ]
    return " ".join(str(value) for value in fields).lower()


def keyword_alignment(
    item: Dict[str, Any],
    must_keywords: Sequence[str],
    reject_keywords: Sequence[str],
    keyword_mode: str,
) -> Tuple[bool, List[str], List[str], str]:
    text = alignment_text(item)
    must = normalize_keywords(must_keywords)
    reject = normalize_keywords(reject_keywords)
    matched = [keyword for keyword in must if keyword in text]
    missing = [keyword for keyword in must if keyword not in text]
    blocked = [keyword for keyword in reject if keyword in text]

    if blocked:
        return False, matched, missing, "reject-keyword:" + ",".join(blocked)
    if must:
        if keyword_mode == "all" and missing:
            return False, matched, missing, "missing-must-keyword:" + ",".join(missing)
        if keyword_mode == "any" and not matched:
            return False, matched, missing, "missing-any-must-keyword:" + ",".join(must)
    return True, matched, missing, ""


def apply_keyword_filters(
    items: Iterable[Dict[str, Any]],
    must_keywords: Sequence[str],
    reject_keywords: Sequence[str],
    keyword_mode: str,
    limit: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    accepted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for item in dedupe_items(items, limit * 5 if limit > 0 else 1000):
        ok, matched, missing, reason = keyword_alignment(item, must_keywords, reject_keywords, keyword_mode)
        decorated = dict(item)
        decorated["matched_keywords"] = matched
        decorated["missing_keywords"] = missing
        if ok:
            accepted.append(decorated)
            if len(accepted) >= limit:
                break
        else:
            decorated["reject_reason"] = reason
            rejected.append(decorated)
    return accepted, rejected


def fixture_items(path: Path) -> List[Dict[str, Any]]:
    data = load_json(path)
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        raw_items = data["items"]
    elif isinstance(data, list):
        raw_items = data
    else:
        raise ValueError("Fixture must be a GitHub search response or an item list.")
    return [normalize_github_item(item) for item in raw_items if isinstance(item, dict)]


def github_headers(token_env: str) -> Dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "codex-git-project-hunting",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get(token_env)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_github_page(
    query: str,
    page: int,
    per_page: int,
    sort: str,
    order: str,
    token_env: str,
    timeout: int,
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    params = {
        "q": query,
        "page": str(page),
        "per_page": str(per_page),
        "sort": sort,
        "order": order,
    }
    url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers=github_headers(token_env))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            headers = dict(response.headers.items())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API error {exc.code}: {body[:500]}") from exc
    data = json.loads(body)
    raw_items = data.get("items", [])
    if not isinstance(raw_items, list):
        raw_items = []
    return [normalize_github_item(item) for item in raw_items if isinstance(item, dict)], headers


def search_github(
    query: str,
    limit: int,
    per_page: int,
    sort: str,
    order: str,
    sleep_seconds: float,
    token_env: str,
    timeout: int,
    fixture: Optional[Path] = None,
    must_keywords: Optional[Sequence[str]] = None,
    reject_keywords: Optional[Sequence[str]] = None,
    keyword_mode: str = "all",
) -> Dict[str, Any]:
    if limit <= 0:
        raise ValueError("--limit must be greater than 0.")
    per_page = max(1, min(per_page, 100))

    if fixture:
        raw_items = fixture_items(fixture)
        items, rejected = apply_keyword_filters(raw_items, must_keywords or [], reject_keywords or [], keyword_mode, limit)
        return {
            "generated_at": utc_now(),
            "source": "fixture",
            "query": query,
            "count": len(items),
            "items": items,
            "rejected_by_alignment": rejected,
        }

    page = 1
    all_items: List[Dict[str, Any]] = []
    rejected_by_alignment: List[Dict[str, Any]] = []
    while len(all_items) < limit:
        page_items, headers = fetch_github_page(query, page, per_page, sort, order, token_env, timeout)
        if not page_items:
            break
        accepted, rejected = apply_keyword_filters(page_items, must_keywords or [], reject_keywords or [], keyword_mode, limit)
        all_items.extend(accepted)
        rejected_by_alignment.extend(rejected)
        all_items = dedupe_items(all_items, limit)

        remaining = headers.get("x-ratelimit-remaining") or headers.get("X-RateLimit-Remaining")
        if remaining == "0":
            reset = headers.get("x-ratelimit-reset") or headers.get("X-RateLimit-Reset") or ""
            raise RuntimeError(f"GitHub rate limit exhausted. Reset epoch: {reset}")

        if len(page_items) < per_page or len(all_items) >= limit:
            break
        page += 1
        time.sleep(max(0.0, sleep_seconds))

    return {
        "generated_at": utc_now(),
        "source": "github-api",
        "query": query,
        "count": len(all_items),
        "items": all_items,
        "rejected_by_alignment": dedupe_items(rejected_by_alignment, max(len(rejected_by_alignment), 1)),
    }


def read_csv_rows(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def existing_csv_keys(path: Path) -> set:
    keys = set()
    for row in read_csv_rows(path):
        key = (row.get("clone_url") or row.get("html_url") or row.get("full_name") or "").strip().lower()
        if key:
            keys.add(key)
    return keys


def append_unique_csv(path: Path, fields: Sequence[str], rows: Iterable[Dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = existing_csv_keys(path)
    write_header = not path.exists()
    count = 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields), extrasaction="ignore")
        if write_header:
            writer.writeheader()
        for row in rows:
            key = (str(row.get("clone_url") or row.get("html_url") or row.get("full_name") or "")).strip().lower()
            if not key or key in existing:
                continue
            writer.writerow({field: row.get(field, "") for field in fields})
            existing.add(key)
            count += 1
    return count


def state_paths(state_dir: Path) -> Tuple[Path, Path]:
    return state_dir / "searched.csv", state_dir / "rejected.csv"


def searched_row(
    item: Dict[str, Any],
    query: str,
    must_keywords: Sequence[str],
    decision: str,
    reason: str = "",
) -> Dict[str, Any]:
    return {
        "seen_at": utc_now(),
        "query": query,
        "full_name": item.get("full_name", ""),
        "clone_url": item.get("clone_url", ""),
        "html_url": item.get("html_url", ""),
        "description": item.get("description", ""),
        "language": item.get("language", ""),
        "stars": item.get("stargazers_count", ""),
        "forks": item.get("forks_count", ""),
        "pushed_at": item.get("pushed_at", ""),
        "must_keywords": ",".join(normalize_keywords(must_keywords)),
        "matched_keywords": ",".join(item.get("matched_keywords", [])),
        "decision": decision,
        "reason": reason,
    }


def rejected_row(
    item: Dict[str, Any],
    query: str,
    must_keywords: Sequence[str],
    reason: str,
    score: Any = "",
    grade: Any = "",
    details: str = "",
) -> Dict[str, Any]:
    return {
        "rejected_at": utc_now(),
        "query": query,
        "full_name": item.get("full_name", ""),
        "clone_url": item.get("clone_url", ""),
        "html_url": item.get("html_url", ""),
        "reason": reason,
        "score": score,
        "grade": grade,
        "must_keywords": ",".join(normalize_keywords(must_keywords)),
        "details": details,
    }


def record_search_state(
    state_dir: Path,
    query: str,
    must_keywords: Sequence[str],
    queued_items: Sequence[Dict[str, Any]],
    rejected_items: Sequence[Dict[str, Any]],
) -> Dict[str, int]:
    searched_csv, rejected_csv = state_paths(state_dir)
    searched_rows = [searched_row(item, query, must_keywords, "queued") for item in queued_items]
    searched_rows.extend(
        searched_row(item, query, must_keywords, "rejected", str(item.get("reject_reason", "")))
        for item in rejected_items
    )
    rejected_rows = [
        rejected_row(item, query, must_keywords, str(item.get("reject_reason", "keyword-alignment-failed")))
        for item in rejected_items
    ]
    return {
        "searched_added": append_unique_csv(searched_csv, SEARCHED_FIELDS, searched_rows),
        "rejected_added": append_unique_csv(rejected_csv, REJECTED_FIELDS, rejected_rows),
    }


def filter_unseen_for_hunt(
    items: Sequence[Dict[str, Any]],
    rejected_items: Sequence[Dict[str, Any]],
    state_dir: Path,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    searched_csv, rejected_csv = state_paths(state_dir)
    known = existing_csv_keys(searched_csv) | existing_csv_keys(rejected_csv)
    skipped = 0
    fresh_items = []
    fresh_rejected = []
    for item in items:
        if item_key(item) in known:
            skipped += 1
        else:
            fresh_items.append(item)
    for item in rejected_items:
        if item_key(item) in known:
            skipped += 1
        else:
            fresh_rejected.append(item)
    return fresh_items, fresh_rejected, skipped


def extract_clone_host(clone_url: str) -> Optional[str]:
    parsed = urllib.parse.urlparse(clone_url)
    if parsed.scheme in {"http", "https", "ssh", "git"}:
        return parsed.hostname
    match = re.match(r"^[^@]+@([^:]+):", clone_url)
    if match:
        return match.group(1)
    return None


def clone_url_allowed(clone_url: str, allow_hosts: Sequence[str], allow_local_paths: bool) -> bool:
    host = extract_clone_host(clone_url)
    if host:
        return host.lower() in {item.lower() for item in allow_hosts}
    parsed = urllib.parse.urlparse(clone_url)
    if parsed.scheme == "file":
        return allow_local_paths
    return allow_local_paths and (Path(clone_url).exists() or clone_url.startswith("."))


def clone_target_name(item: Dict[str, Any]) -> str:
    full_name = str(item.get("full_name") or "").strip()
    if full_name:
        return stable_slug(full_name.replace("/", "__"))
    clone_url = str(item.get("clone_url") or item.get("html_url") or "repo")
    base = Path(urllib.parse.urlparse(clone_url).path).name.replace(".git", "")
    digest = hashlib.sha1(clone_url.encode("utf-8")).hexdigest()[:8]
    return stable_slug(f"{base}-{digest}")


def run_clone(clone_url: str, target: Path, depth: int, timeout: int, allow_local_paths: bool) -> Tuple[int, str]:
    localish = not extract_clone_host(clone_url)
    command = ["git", "clone"]
    if not (localish and allow_local_paths):
        command.extend(["--filter=blob:none"])
    if depth > 0:
        command.extend(["--depth", str(depth)])
    command.extend([clone_url, str(target)])
    proc = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def clone_queue(
    queue_path: Path,
    dest: Path,
    manifest_path: Path,
    limit: int,
    depth: int,
    timeout: int,
    allow_hosts: Sequence[str],
    allow_local_paths: bool,
) -> Dict[str, Any]:
    items = queue_items(load_json(queue_path))[:limit]
    dest.mkdir(parents=True, exist_ok=True)
    repos: List[Dict[str, Any]] = []

    for item in items:
        clone_url = str(item.get("clone_url") or "")
        target = dest / clone_target_name(item)
        record = {
            "full_name": item.get("full_name") or "",
            "clone_url": clone_url,
            "html_url": item.get("html_url") or "",
            "path": str(target),
            "status": "pending",
            "message": "",
        }

        if not clone_url:
            record.update(status="failed", message="missing clone_url")
        elif not clone_url_allowed(clone_url, allow_hosts, allow_local_paths):
            record.update(status="failed", message=f"clone_url host is not allowed: {clone_url}")
        elif (target / ".git").exists():
            record.update(status="skipped", message="repository already exists")
        elif target.exists() and any(target.iterdir()):
            record.update(status="failed", message="target exists and is not an empty git repo")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                shutil.rmtree(target)
            try:
                returncode, output = run_clone(clone_url, target, depth, timeout, allow_local_paths)
            except subprocess.TimeoutExpired:
                record.update(status="failed", message=f"git clone timed out after {timeout}s")
            else:
                if returncode == 0:
                    record.update(status="cloned", message=output[-500:])
                else:
                    if target.exists() and not any(target.iterdir()):
                        target.rmdir()
                    record.update(status="failed", message=output[-1000:])
        repos.append(record)

    manifest = {
        "generated_at": utc_now(),
        "queue": str(queue_path),
        "dest": str(dest),
        "count": len(repos),
        "repos": repos,
    }
    save_json(manifest_path, manifest)
    return manifest


def should_skip_dir(path: Path) -> bool:
    return path.name in SKIP_DIRS


def is_binary_file(path: Path) -> bool:
    try:
        chunk = path.read_bytes()[:4096]
    except OSError:
        return True
    return b"\0" in chunk


def read_text_limited(path: Path, max_bytes: int) -> str:
    try:
        with path.open("rb") as handle:
            data = handle.read(max_bytes)
    except OSError:
        return ""
    return data.decode("utf-8", errors="ignore")


def add_finding(
    findings: List[Dict[str, Any]],
    severity: str,
    category: str,
    message: str,
    path: Optional[Path] = None,
    line: Optional[int] = None,
) -> None:
    finding: Dict[str, Any] = {
        "severity": severity,
        "category": category,
        "message": message,
    }
    if path is not None:
        finding["path"] = str(path)
    if line is not None:
        finding["line"] = line
    findings.append(finding)


def line_number_for_match(text: str, start: int) -> int:
    return text.count("\n", 0, start) + 1


def inspect_text_file(repo: Path, path: Path, text: str, findings: List[Dict[str, Any]]) -> None:
    rel = path.relative_to(repo)
    for pattern_name, pattern in SECRET_PATTERNS:
        match = pattern.search(text)
        if match:
            add_finding(
                findings,
                "high",
                "secret-pattern",
                f"Possible {pattern_name} detected.",
                rel,
                line_number_for_match(text, match.start()),
            )
    ext = path.suffix.lower()
    if ext in {".js", ".jsx", ".ts", ".tsx", ".py", ".sh", ".bash", ".zsh"}:
        for pattern_name, pattern in UNSAFE_CODE_PATTERNS:
            match = pattern.search(text)
            if match:
                add_finding(
                    findings,
                    "medium",
                    "unsafe-code",
                    f"Review {pattern_name} pattern.",
                    rel,
                    line_number_for_match(text, match.start()),
                )


def inspect_package_json(repo: Path, path: Path, findings: List[Dict[str, Any]]) -> None:
    text = read_text_limited(path, 1024 * 1024)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return
    scripts = data.get("scripts")
    if not isinstance(scripts, dict):
        return
    rel = path.relative_to(repo)
    for name, value in scripts.items():
        if not isinstance(value, str):
            continue
        for pattern_name, pattern, severity in DANGEROUS_SCRIPT_PATTERNS:
            if pattern.search(value):
                add_finding(
                    findings,
                    severity,
                    "dangerous-install",
                    f"package.json script '{name}' matches {pattern_name}.",
                    rel,
                )
        if name in {"preinstall", "install", "postinstall", "prepare"} and re.search(r"(curl|wget|bash|sh|node\s+-e)", value):
            add_finding(
                findings,
                "medium",
                "dangerous-install",
                f"package.json lifecycle script '{name}' needs manual review.",
                rel,
            )


def git_last_commit(repo: Path) -> str:
    if not (repo / ".git").exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%cI"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def score_from_findings(findings: Sequence[Dict[str, Any]]) -> Tuple[int, str]:
    score = 100
    for finding in findings:
        severity = finding.get("severity")
        if severity == "high":
            score -= 20
        elif severity == "medium":
            score -= 10
        elif severity == "low":
            score -= 4
    score = max(0, min(100, score))
    if score >= 90:
        grade = "A"
    elif score >= 75:
        grade = "B"
    elif score >= 60:
        grade = "C"
    elif score >= 40:
        grade = "D"
    else:
        grade = "F"
    return score, grade


def audit_repo(repo: Path, max_file_bytes: int = 1024 * 1024) -> Dict[str, Any]:
    findings: List[Dict[str, Any]] = []
    root_names = {child.name.lower() for child in repo.iterdir()} if repo.exists() else set()
    has_readme = bool(root_names & README_NAMES)
    has_license = bool(root_names & LICENSE_NAMES)
    if not has_readme:
        add_finding(findings, "low", "readme-missing", "No root README was found.")
    if not has_license:
        add_finding(findings, "low", "license-missing", "No root license file was found.")

    files = 0
    total_bytes = 0
    language_files: Dict[str, int] = {}
    package_files: List[str] = []

    for current, dirs, filenames in os.walk(repo):
        current_path = Path(current)
        dirs[:] = [name for name in dirs if not should_skip_dir(current_path / name)]
        for filename in filenames:
            path = current_path / filename
            rel = path.relative_to(repo)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            files += 1
            total_bytes += size

            if filename in PACKAGE_FILES:
                package_files.append(str(rel))
            language = LANGUAGE_EXTENSIONS.get(path.suffix.lower())
            if language:
                language_files[language] = language_files.get(language, 0) + 1
            if size > max_file_bytes:
                add_finding(findings, "low", "large-file", f"File is larger than {max_file_bytes} bytes.", rel)
                continue
            if is_binary_file(path):
                continue
            text = read_text_limited(path, max_file_bytes)
            inspect_text_file(repo, path, text, findings)
            if filename == "package.json":
                inspect_package_json(repo, path, findings)

    score, grade = score_from_findings(findings)
    return {
        "name": repo.name,
        "path": str(repo),
        "score": score,
        "grade": grade,
        "last_commit": git_last_commit(repo),
        "facts": {
            "file_count": files,
            "total_bytes": total_bytes,
            "has_readme": has_readme,
            "has_license": has_license,
            "package_files": sorted(package_files),
            "language_files": dict(sorted(language_files.items())),
        },
        "findings": findings,
    }


def repos_from_manifest(manifest_path: Path) -> List[Path]:
    data = load_json(manifest_path)
    repos = []
    for item in data.get("repos", []):
        if not isinstance(item, dict):
            continue
        if item.get("status") in {"cloned", "skipped"} and item.get("path"):
            path = Path(str(item["path"]))
            if path.exists():
                repos.append(path)
    return repos


def repos_from_root(root: Path) -> List[Path]:
    if (root / ".git").exists():
        return [root]
    repos = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / ".git").exists():
            repos.append(child)
    return repos


def build_audit_report(repos: Sequence[Path], max_file_bytes: int) -> Dict[str, Any]:
    audited = [audit_repo(repo, max_file_bytes=max_file_bytes) for repo in repos]
    severity_counts = {"high": 0, "medium": 0, "low": 0}
    for repo in audited:
        for finding in repo["findings"]:
            severity = finding.get("severity")
            if severity in severity_counts:
                severity_counts[severity] += 1
    return {
        "generated_at": utc_now(),
        "count": len(audited),
        "summary": {
            "average_score": round(sum(item["score"] for item in audited) / len(audited), 1) if audited else 0,
            "severity_counts": severity_counts,
        },
        "repos": sorted(audited, key=lambda item: (-item["score"], item["name"])),
    }


def write_markdown_report(report: Dict[str, Any], path: Path) -> None:
    lines = [
        "# Git Project Hunting Report",
        "",
        f"Generated: {report['generated_at']}",
        f"Repositories: {report['count']}",
        f"Average score: {report['summary']['average_score']}",
        "",
        "| Repo | Score | Grade | High | Medium | Low | Notes |",
        "| --- | ---: | :---: | ---: | ---: | ---: | --- |",
    ]
    for repo in report["repos"]:
        counts = {"high": 0, "medium": 0, "low": 0}
        for finding in repo["findings"]:
            severity = finding.get("severity")
            if severity in counts:
                counts[severity] += 1
        facts = repo["facts"]
        notes = []
        if facts["has_readme"]:
            notes.append("README")
        if facts["has_license"]:
            notes.append("license")
        if facts["package_files"]:
            notes.append(", ".join(facts["package_files"][:3]))
        lines.append(
            f"| `{repo['name']}` | {repo['score']} | {repo['grade']} | "
            f"{counts['high']} | {counts['medium']} | {counts['low']} | {'; '.join(notes)} |"
        )
    lines.extend(["", "## Findings", ""])
    for repo in report["repos"]:
        if not repo["findings"]:
            continue
        lines.append(f"### {repo['name']}")
        for finding in repo["findings"][:20]:
            location = finding.get("path", "")
            if finding.get("line"):
                location = f"{location}:{finding['line']}"
            prefix = f"- [{finding['severity']}] {finding['category']}"
            lines.append(f"{prefix}: {finding['message']} {location}".rstrip())
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def clone_record_by_path(manifest: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    records = {}
    for repo in manifest.get("repos", []):
        if isinstance(repo, dict) and repo.get("path"):
            records[str(Path(str(repo["path"])))] = repo
    return records


def high_finding_count(repo_report: Dict[str, Any]) -> int:
    return sum(1 for finding in repo_report.get("findings", []) if finding.get("severity") == "high")


def record_hunt_rejections(
    state_dir: Path,
    query: str,
    must_keywords: Sequence[str],
    manifest: Dict[str, Any],
    report: Dict[str, Any],
    min_score: int,
    max_high_findings: int,
) -> int:
    _, rejected_csv = state_paths(state_dir)
    rows: List[Dict[str, Any]] = []
    for repo in manifest.get("repos", []):
        if not isinstance(repo, dict):
            continue
        if repo.get("status") == "failed":
            rows.append(
                rejected_row(
                    repo,
                    query,
                    must_keywords,
                    "clone-failed",
                    details=str(repo.get("message", ""))[:500],
                )
            )

    records_by_path = clone_record_by_path(manifest)
    for repo_report in report.get("repos", []):
        record = records_by_path.get(str(Path(str(repo_report.get("path", "")))))
        if not record:
            record = {
                "full_name": repo_report.get("name", ""),
                "clone_url": "",
                "html_url": "",
            }
        high_count = high_finding_count(repo_report)
        score = int(repo_report.get("score", 0))
        reasons = []
        if score < min_score:
            reasons.append(f"score-below-{min_score}")
        if high_count > max_high_findings:
            reasons.append(f"high-findings>{max_high_findings}")
        if reasons:
            rows.append(
                rejected_row(
                    record,
                    query,
                    must_keywords,
                    ";".join(reasons),
                    score=repo_report.get("score", ""),
                    grade=repo_report.get("grade", ""),
                    details=f"high_findings={high_count}",
                )
            )
    return append_unique_csv(rejected_csv, REJECTED_FIELDS, rows)


def cmd_search(args: argparse.Namespace) -> int:
    result = search_github(
        query=args.query,
        limit=args.limit,
        per_page=args.per_page,
        sort=args.sort,
        order=args.order,
        sleep_seconds=args.sleep,
        token_env=args.token_env,
        timeout=args.timeout,
        fixture=Path(args.fixture) if args.fixture else None,
        must_keywords=args.must_keyword,
        reject_keywords=args.reject_keyword,
        keyword_mode=args.keyword_mode,
    )
    save_json(Path(args.output), result)
    if args.state_dir:
        stats = record_search_state(
            Path(args.state_dir),
            args.query,
            args.must_keyword,
            result["items"],
            result.get("rejected_by_alignment", []),
        )
        print(f"State updated: {stats}")
    print(f"Wrote {result['count']} aligned queue items to {args.output}")
    return 0


def cmd_clone(args: argparse.Namespace) -> int:
    manifest = clone_queue(
        queue_path=Path(args.queue),
        dest=Path(args.dest),
        manifest_path=Path(args.manifest),
        limit=args.limit,
        depth=args.depth,
        timeout=args.timeout,
        allow_hosts=args.allow_host,
        allow_local_paths=args.allow_local_paths,
    )
    statuses: Dict[str, int] = {}
    for repo in manifest["repos"]:
        statuses[repo["status"]] = statuses.get(repo["status"], 0) + 1
    print(f"Wrote clone manifest to {args.manifest}: {statuses}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    if args.manifest:
        repos = repos_from_manifest(Path(args.manifest))
    else:
        repos = repos_from_root(Path(args.root))
    report = build_audit_report(repos, max_file_bytes=args.max_file_bytes)
    save_json(Path(args.output), report)
    if args.markdown:
        write_markdown_report(report, Path(args.markdown))
    print(f"Audited {report['count']} repositories. JSON: {args.output}")
    return 0


def run_hunt(args: argparse.Namespace) -> Dict[str, Any]:
    workdir = Path(args.workdir)
    state_dir = workdir / "state"
    queue_path = workdir / "queue.json"
    repo_dir = workdir / "repos"
    manifest_path = workdir / "clone-manifest.json"
    report_path = workdir / "audit-report.json"
    markdown_path = workdir / "audit-report.md"
    workdir.mkdir(parents=True, exist_ok=True)

    search_result = search_github(
        query=args.query,
        limit=args.limit,
        per_page=args.per_page,
        sort=args.sort,
        order=args.order,
        sleep_seconds=args.sleep,
        token_env=args.token_env,
        timeout=args.timeout,
        fixture=Path(args.fixture) if args.fixture else None,
        must_keywords=args.must_keyword,
        reject_keywords=args.reject_keyword,
        keyword_mode=args.keyword_mode,
    )
    fresh_items, fresh_rejected, skipped_known = filter_unseen_for_hunt(
        search_result["items"],
        search_result.get("rejected_by_alignment", []),
        state_dir,
    )
    record_stats = record_search_state(state_dir, args.query, args.must_keyword, fresh_items, fresh_rejected)
    queue = {
        "generated_at": utc_now(),
        "query": args.query,
        "must_keywords": normalize_keywords(args.must_keyword),
        "count": len(fresh_items),
        "items": fresh_items,
    }
    save_json(queue_path, queue)
    manifest = clone_queue(
        queue_path=queue_path,
        dest=repo_dir,
        manifest_path=manifest_path,
        limit=args.limit,
        depth=args.depth,
        timeout=args.clone_timeout,
        allow_hosts=args.allow_host,
        allow_local_paths=args.allow_local_paths,
    )
    repos = repos_from_manifest(manifest_path)
    report = build_audit_report(repos, max_file_bytes=args.max_file_bytes)
    save_json(report_path, report)
    write_markdown_report(report, markdown_path)
    post_audit_rejected = record_hunt_rejections(
        state_dir,
        args.query,
        args.must_keyword,
        manifest,
        report,
        min_score=args.min_score,
        max_high_findings=args.max_high_findings,
    )
    return {
        "workdir": str(workdir),
        "queue": str(queue_path),
        "manifest": str(manifest_path),
        "report": str(report_path),
        "markdown": str(markdown_path),
        "searched_csv": str(state_dir / "searched.csv"),
        "rejected_csv": str(state_dir / "rejected.csv"),
        "queued": len(fresh_items),
        "skipped_known": skipped_known,
        "record_stats": record_stats,
        "post_audit_rejected_added": post_audit_rejected,
    }


def cmd_hunt(args: argparse.Namespace) -> int:
    summary = run_hunt(args)
    print("Hunt complete:")
    for key in [
        "queued",
        "skipped_known",
        "post_audit_rejected_added",
        "searched_csv",
        "rejected_csv",
        "markdown",
    ]:
        print(f"  {key}: {summary[key]}")
    return 0


def add_search_filter_args(parser: argparse.ArgumentParser, required: bool) -> None:
    parser.add_argument(
        "--must-keyword",
        action="append",
        required=required,
        help="Mandatory alignment keyword. Repeat for multiple keywords.",
    )
    parser.add_argument(
        "--reject-keyword",
        action="append",
        default=[],
        help="Keyword that rejects a candidate when present. Repeat for multiple keywords.",
    )
    parser.add_argument("--keyword-mode", default="all", choices=["all", "any"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    search = sub.add_parser("search", help="Search GitHub repositories into an aligned queue JSON.")
    search.add_argument("--query", required=True)
    search.add_argument("--output", required=True)
    search.add_argument("--state-dir", help="Optional directory containing searched.csv and rejected.csv.")
    search.add_argument("--limit", type=int, default=25)
    search.add_argument("--per-page", type=int, default=50)
    search.add_argument("--sort", default="stars")
    search.add_argument("--order", default="desc", choices=["asc", "desc"])
    search.add_argument("--sleep", type=float, default=2.0)
    search.add_argument("--token-env", default="GITHUB_TOKEN")
    search.add_argument("--timeout", type=int, default=30)
    search.add_argument("--fixture", help="Offline GitHub search response fixture for tests.")
    add_search_filter_args(search, required=True)
    search.set_defaults(func=cmd_search)

    clone = sub.add_parser("clone", help="Clone repositories from a queue JSON.")
    clone.add_argument("--queue", required=True)
    clone.add_argument("--dest", required=True)
    clone.add_argument("--manifest", required=True)
    clone.add_argument("--limit", type=int, default=25)
    clone.add_argument("--depth", type=int, default=1)
    clone.add_argument("--timeout", type=int, default=120)
    clone.add_argument("--allow-host", action="append", default=["github.com"])
    clone.add_argument("--allow-local-paths", action="store_true", help="Allow local/file clone URLs; intended for tests.")
    clone.set_defaults(func=cmd_clone)

    audit = sub.add_parser("audit", help="Audit cloned repositories.")
    source = audit.add_mutually_exclusive_group(required=True)
    source.add_argument("--manifest")
    source.add_argument("--root")
    audit.add_argument("--output", required=True)
    audit.add_argument("--markdown")
    audit.add_argument("--max-file-bytes", type=int, default=1024 * 1024)
    audit.set_defaults(func=cmd_audit)

    hunt = sub.add_parser("hunt", help="Run one hunting cycle with searched/rejected CSV state.")
    hunt.add_argument("--query", required=True)
    hunt.add_argument("--workdir", required=True)
    hunt.add_argument("--limit", type=int, default=25)
    hunt.add_argument("--per-page", type=int, default=50)
    hunt.add_argument("--sort", default="stars")
    hunt.add_argument("--order", default="desc", choices=["asc", "desc"])
    hunt.add_argument("--sleep", type=float, default=2.0)
    hunt.add_argument("--token-env", default="GITHUB_TOKEN")
    hunt.add_argument("--timeout", type=int, default=30)
    hunt.add_argument("--fixture")
    hunt.add_argument("--depth", type=int, default=1)
    hunt.add_argument("--clone-timeout", type=int, default=120)
    hunt.add_argument("--allow-host", action="append", default=["github.com"])
    hunt.add_argument("--allow-local-paths", action="store_true")
    hunt.add_argument("--max-file-bytes", type=int, default=1024 * 1024)
    hunt.add_argument("--min-score", type=int, default=75)
    hunt.add_argument("--max-high-findings", type=int, default=0)
    add_search_filter_args(hunt, required=True)
    hunt.set_defaults(func=cmd_hunt)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
