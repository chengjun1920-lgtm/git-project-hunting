#!/usr/bin/env python3
"""Produce numbered Fable 5 web project cases with verified screenshots."""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
CAPTURE_SCRIPT = SCRIPT_DIR / "capture_evidence.cjs"
DEFAULT_NODE_BIN = "/Users/deepwisdom/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node"
DEFAULT_NODE_PATH = "/Users/deepwisdom/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules"

sys.path.insert(0, str(SCRIPT_DIR))
import git_project_hunting as gh  # noqa: E402


CHINESE_NUMERALS = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

WEB_HINTS = {
    "web",
    "网页",
    "网站",
    "前端",
    "browser",
    "html",
    "react",
    "vite",
    "next",
    "vue",
    "svelte",
    "three",
    "game",
    "dashboard",
    "tool",
    "demo",
    "app",
}

FABLE5_RE = re.compile(r"\bclaude[-_\s]*fable[-_\s]*5\b|\bfable[-_\s]*5\b|\bfable5\b", re.I)


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def parse_count(text: str, default: int = 5) -> int:
    match = re.search(r"(\d+)\s*个?", text)
    if match:
        return max(1, min(int(match.group(1)), 50))
    match = re.search(r"([一二两三四五六七八九十])\s*个?", text)
    if match:
        return CHINESE_NUMERALS.get(match.group(1), default)
    return default


def parse_request(prompt: str) -> Dict[str, Any]:
    count = parse_count(prompt)
    lower = prompt.lower()
    wants_fable5 = bool(FABLE5_RE.search(prompt) or ("fable" in lower and "5" in lower))
    wants_web = any(hint in lower for hint in WEB_HINTS) or any(hint in prompt for hint in WEB_HINTS)
    keywords = ["fable"]
    if wants_web:
        keywords.append("web")
    return {
        "prompt": prompt,
        "target": count,
        "wants_fable5": wants_fable5,
        "wants_web": wants_web,
        "must_keywords": keywords,
        "kind": "web项目" if wants_web else "项目",
    }


def default_queries(spec: Dict[str, Any]) -> List[str]:
    if spec.get("wants_web"):
        return [
            '"Fable 5" web app',
            '"Fable5" web app',
            '"Claude Fable 5" app',
            '"claude-fable-5" game',
            '"Fable 5" interactive',
            '"Fable 5" dashboard',
        ]
    return ['"Fable 5"', '"Fable5"', '"Claude Fable 5"', '"claude-fable-5"']


def log(log_path: Path, message: object) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(message, bytes):
        text = message.decode("utf-8", errors="replace")
    else:
        text = str(message)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(text.rstrip() + "\n")


def run(command: List[str], cwd: Path, log_path: Path, timeout: int, env: Optional[Dict[str, str]] = None) -> bool:
    log(log_path, "$ " + " ".join(command))
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    try:
        proc = subprocess.run(
            command,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
            env=merged_env,
        )
    except subprocess.TimeoutExpired as exc:
        log(log_path, f"TIMEOUT after {timeout}s")
        if exc.stdout:
            log(log_path, exc.stdout)
        return False
    log(log_path, proc.stdout or "")
    log(log_path, f"exit={proc.returncode}")
    return proc.returncode == 0


def stable_slug(value: str) -> str:
    return gh.stable_slug(value.replace("/", "__"))


def item_text(item: Dict[str, Any]) -> str:
    parts = [
        item.get("full_name", ""),
        item.get("name", ""),
        item.get("description", ""),
        item.get("language", ""),
        item.get("html_url", ""),
        " ".join(item.get("topics", []) if isinstance(item.get("topics"), list) else []),
    ]
    return " ".join(str(part) for part in parts)


def strict_fable5(item: Dict[str, Any]) -> bool:
    return bool(FABLE5_RE.search(item_text(item)))


def web_likeness(item: Dict[str, Any]) -> int:
    text = item_text(item).lower()
    score = 0
    for hint in WEB_HINTS:
        if hint.lower() in text:
            score += 2
    if any(term in text for term in ("game", "dashboard", "interactive", "tool", "demo", "app")):
        score += 4
    if any(term in text for term in ("tutorial", "guide", "awesome", "readme", "prompt")):
        score -= 5
    score += min(5, int(item.get("stargazers_count") or 0) // 50)
    return score


def discover_candidates(args: argparse.Namespace, spec: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    raw: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    queries = [args.query] if args.query else default_queries(spec)
    per_query = max(args.target * 3, args.per_query)
    for query in queries:
        result = gh.search_github(
            query=query,
            limit=per_query,
            per_page=args.per_page,
            sort=args.sort,
            order=args.order,
            sleep_seconds=args.sleep,
            token_env=args.token_env,
            timeout=args.timeout,
            fixture=Path(args.fixture) if args.fixture else None,
            must_keywords=[],
            reject_keywords=args.reject_keyword,
            keyword_mode="all",
        )
        for item in result.get("items", []):
            item = dict(item)
            item["source_query"] = query
            if strict_fable5(item):
                raw.append(item)
            else:
                item["reject_reason"] = "not-strict-fable5"
                rejected.append(item)
        for item in result.get("rejected_by_alignment", []):
            item = dict(item)
            item["source_query"] = query
            rejected.append(item)
        if args.fixture:
            break
    raw = gh.dedupe_items(raw, max(len(raw), 1))
    raw.sort(key=lambda item: (web_likeness(item), int(item.get("stargazers_count") or 0)), reverse=True)
    return raw, gh.dedupe_items(rejected, max(len(rejected), 1))


def find_static_root(source_dir: Path) -> Optional[Path]:
    candidates = [
        source_dir,
        source_dir / "public",
        source_dir / "dist",
        source_dir / "build",
        source_dir / "docs",
        source_dir / "app",
        source_dir / "src",
    ]
    for candidate in candidates:
        if (candidate / "index.html").exists():
            return candidate
    ignored = {".git", "node_modules", ".next", "vendor", "dist", "build"}
    for index_file in source_dir.glob("**/index.html"):
        rel_parts = index_file.relative_to(source_dir).parts
        if ignored.intersection(rel_parts):
            continue
        if len(rel_parts) <= 4:
            return index_file.parent
    return None


def package_roots(source_dir: Path) -> List[Path]:
    roots = []
    ignored = {".git", "node_modules", ".next", "vendor"}
    for package_path in source_dir.rglob("package.json"):
        rel_parts = package_path.relative_to(source_dir).parts
        if ignored.intersection(rel_parts):
            continue
        if len(rel_parts) <= 5:
            roots.append(package_path.parent)
    roots.sort(key=lambda path: (len(path.relative_to(source_dir).parts), str(path)))
    return roots


def load_package(root: Path) -> Dict[str, Any]:
    package_path = root / "package.json"
    if not package_path.exists():
        return {}
    try:
        return json.loads(package_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def package_manager(root: Path) -> str:
    if (root / "pnpm-lock.yaml").exists() and shutil.which("pnpm"):
        return "pnpm"
    if (root / "yarn.lock").exists() and shutil.which("yarn"):
        return "yarn"
    return "npm"


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def detect_runtime(source_dir: Path, port: int) -> Dict[str, Any]:
    for root in package_roots(source_dir):
        package = load_package(root)
        if not package or not shutil.which("npm"):
            continue
        scripts = package.get("scripts") or {}
        script_name = next((name for name in ("dev", "start", "serve", "preview") if name in scripts), "")
        if not script_name:
            continue
        pm = package_manager(root)
        command = [pm, "run", script_name]
        deps_text = json.dumps({**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}).lower()
        if "next" in deps_text and script_name in {"dev", "start"}:
            command.extend(["--", "--hostname", "127.0.0.1", "--port", str(port)])
        elif script_name in {"dev", "serve", "preview"}:
            command.extend(["--", "--host", "127.0.0.1", "--port", str(port)])
        rel = "." if root == source_dir else str(root.relative_to(source_dir))
        return {
            "kind": "node",
            "install": [pm, "install"],
            "command": command,
            "root": str(root),
            "note": f"{pm} run {script_name} in {rel}",
        }
    static_root = find_static_root(source_dir)
    if static_root:
        return {
            "kind": "static",
            "install": None,
            "command": ["python3", "-m", "http.server", str(port), "--bind", "127.0.0.1"],
            "root": str(static_root),
            "note": f"static index.html at {static_root.relative_to(source_dir) if static_root != source_dir else '.'}",
        }
    return {"kind": "unsupported", "install": None, "command": None, "root": str(source_dir), "note": "no runnable web entry detected"}


def start_server(runtime: Dict[str, Any], port: int, log_path: Path) -> subprocess.Popen:
    command = list(runtime["command"])
    cwd = Path(str(runtime["root"])).resolve()
    env = os.environ.copy()
    env.update({"BROWSER": "none", "HOST": "127.0.0.1", "PORT": str(port), "CI": "1"})
    log(log_path, "$ " + " ".join(command))
    handle = log_path.open("a", encoding="utf-8")
    proc = subprocess.Popen(command, cwd=str(cwd), stdout=handle, stderr=subprocess.STDOUT, text=True, env=env)
    setattr(proc, "_git_project_hunting_log_handle", handle)
    return proc


def wait_for_http(url: str, log_path: Path, timeout: int) -> bool:
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=4) as response:
                status = int(response.status)
                log(log_path, f"HTTP {status} {url}")
                if 200 <= status < 500:
                    return True
        except Exception as exc:
            last_error = str(exc)
        time.sleep(0.5)
    log(log_path, f"HTTP wait failed: {last_error}")
    return False


def node_executable() -> str:
    return shutil.which("node") or (DEFAULT_NODE_BIN if Path(DEFAULT_NODE_BIN).exists() else "node")


def node_path() -> str:
    return os.environ.get("NODE_PATH") or (DEFAULT_NODE_PATH if Path(DEFAULT_NODE_PATH).exists() else "")


def load_capture_report(evidence_dir: Path) -> Dict[str, Any]:
    report_path = evidence_dir / "report.json"
    if not report_path.exists():
        return {}
    try:
        return json.loads(report_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def capture_with_node(url: str, evidence_dir: Path, log_path: Path, max_screenshots: int) -> Dict[str, Any]:
    env = {}
    if node_path():
        env["NODE_PATH"] = node_path()
    ok = run(
        [node_executable(), str(CAPTURE_SCRIPT), url, str(evidence_dir.resolve()), str(max_screenshots)],
        evidence_dir,
        log_path,
        100,
        env=env,
    )
    report = load_capture_report(evidence_dir)
    report["captureOk"] = bool(ok and (evidence_dir / "screenshot.png").exists())
    return report


def clone_repo(item: Dict[str, Any], source_dir: Path, log_path: Path, clean: bool, allow_local_paths: bool) -> bool:
    if clean and source_dir.exists():
        shutil.rmtree(source_dir)
    clone_url = str(item.get("clone_url") or item.get("html_url") or "")
    if not clone_url:
        log(log_path, "missing clone url")
        return False
    if not gh.clone_url_allowed(clone_url, ["github.com"], allow_local_paths):
        log(log_path, f"clone url rejected by host policy: {clone_url}")
        return False
    source_dir.parent.mkdir(parents=True, exist_ok=True)
    command = ["git", "clone", "--depth", "1", clone_url, str(source_dir.resolve())]
    return run(command, source_dir.parent, log_path, 240)


def detect_framework(source_dir: Path, item: Dict[str, Any], runtime: Dict[str, Any]) -> str:
    labels = []
    if runtime.get("kind") == "static":
        labels.append("plain HTML")
    if runtime.get("kind") == "node":
        labels.append("Web/Node.js")
    for root in package_roots(source_dir):
        package = load_package(root)
        deps = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
        dep_names = " ".join(deps).lower()
        for label, needle in [
            ("Vite", "vite"),
            ("React", "react"),
            ("Next.js", "next"),
            ("Vue", "vue"),
            ("Svelte", "svelte"),
            ("Three.js", "three"),
            ("Phaser", "phaser"),
        ]:
            if needle in dep_names:
                labels.append(label)
    if not labels and item.get("language"):
        labels.append(str(item["language"]))
    deduped = []
    for label in labels:
        if label and label not in deduped:
            deduped.append(label)
    return ", ".join(deduped) or "unknown"


def write_case_readme(case_dir: Path, result: Dict[str, Any]) -> None:
    readme = f"""# {result.get('case_id', case_dir.name)}: {result.get('project_name', '')}

Source: {result.get('repo_url', '')}

Description: {result.get('description', '')}

Framework: {result.get('framework', '')}

Visual Score: {result.get('visual_score', 0)}

Showcase Ready: {'yes' if result.get('showcase_ready') else 'no'}

Runtime: {result.get('runtime', {}).get('note', '')}

Verified: {'yes' if result.get('verified') else 'no'}

## Structure

- `source/`: cloned repository source
- `evidence/01-initial.png`: first loaded page state
- `evidence/02-interaction.png`: after automatic interaction, when captured
- `evidence/03-result.png`: running/result state, when captured
- `evidence/screenshot.png`: selected primary evidence image
- `evidence/report.json`: visual metrics and screening report
- `evidence/run.log`: clone/install/server/screenshot logs
- `case.json`: machine-readable metadata
"""
    (case_dir / "README.md").write_text(readme, encoding="utf-8")


def build_case(
    case_id: str,
    item: Dict[str, Any],
    case_dir: Path,
    clean: bool,
    install: bool,
    install_timeout: int,
    server_timeout: int,
    max_screenshots: int,
    min_visual_score: int,
    allow_local_paths: bool,
) -> Dict[str, Any]:
    if clean and case_dir.exists():
        shutil.rmtree(case_dir)
    evidence_dir = case_dir / "evidence"
    source_dir = case_dir / "source"
    log_path = evidence_dir / "run.log"
    case_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    log_path.write_text(f"case {case_id}\nrepo {item.get('clone_url') or item.get('html_url')}\n", encoding="utf-8")

    result = {
        "case_id": case_id,
        "project_name": item.get("full_name") or item.get("name") or case_id,
        "repo_url": item.get("html_url") or item.get("clone_url") or "",
        "clone_url": item.get("clone_url") or "",
        "description": item.get("description") or "",
        "language": item.get("language") or "",
        "framework": "",
        "verified": False,
        "showcase_ready": False,
        "visual_score": 0,
        "runtime": {},
        "evidence": {
            "primary_screenshot": str(evidence_dir / "screenshot.png"),
            "screenshots": [],
            "report": str(evidence_dir / "report.json"),
            "log": str(log_path),
        },
        "checked_at": utc_now(),
        "note": "",
    }

    if not clone_repo(item, source_dir, log_path, clean, allow_local_paths):
        result["note"] = "clone failed"
        write_case_readme(case_dir, result)
        (case_dir / "case.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return result

    port = pick_free_port()
    runtime = detect_runtime(source_dir, port)
    result["runtime"] = runtime
    result["framework"] = detect_framework(source_dir, item, runtime)
    log(log_path, "runtime=" + json.dumps(runtime, ensure_ascii=False))
    if not runtime.get("command"):
        result["note"] = runtime.get("note", "unsupported")
        write_case_readme(case_dir, result)
        (case_dir / "case.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return result

    install_cmd = runtime.get("install")
    if install and install_cmd:
        if not run(list(install_cmd), Path(str(runtime["root"])), log_path, install_timeout):
            result["note"] = "dependency install failed"
            write_case_readme(case_dir, result)
            (case_dir / "case.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            return result

    proc = None
    try:
        proc = start_server(runtime, port, log_path)
        url = f"http://127.0.0.1:{port}"
        result["runtime"]["url"] = url
        if not wait_for_http(url, log_path, server_timeout):
            result["note"] = "server did not respond"
            return result
        report = capture_with_node(url, evidence_dir, log_path, max_screenshots)
        screenshots = report.get("screenshots") or []
        result["visual_score"] = int(report.get("score") or 0)
        result["showcase_ready"] = bool(report.get("showcaseReady") and result["visual_score"] >= min_visual_score)
        result["evidence"]["screenshots"] = [str(evidence_dir / item) for item in screenshots]
        result["evidence"]["capture_report"] = report
        if report.get("captureOk"):
            result["verified"] = True
            result["note"] = f"verified with evidence; visual_score={result['visual_score']}; showcase_ready={result['showcase_ready']}"
        else:
            result["note"] = "screenshot capture failed"
        return result
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if proc is not None:
            handle = getattr(proc, "_git_project_hunting_log_handle", None)
            if handle is not None:
                handle.close()
        write_case_readme(case_dir, result)
        (case_dir / "case.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_manifest(cases_dir: Path, manifest: List[Dict[str, Any]]) -> None:
    cases_dir.mkdir(parents=True, exist_ok=True)
    (cases_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    fields = [
        "case_id",
        "project_name",
        "repo_url",
        "verified",
        "showcase_ready",
        "visual_score",
        "framework",
        "primary_screenshot",
        "report",
        "log",
        "note",
    ]
    with (cases_dir / "manifest.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in manifest:
            evidence = item.get("evidence", {})
            writer.writerow(
                {
                    "case_id": item.get("case_id", ""),
                    "project_name": item.get("project_name", ""),
                    "repo_url": item.get("repo_url", ""),
                    "verified": item.get("verified", False),
                    "showcase_ready": item.get("showcase_ready", False),
                    "visual_score": item.get("visual_score", 0),
                    "framework": item.get("framework", ""),
                    "primary_screenshot": evidence.get("primary_screenshot", ""),
                    "report": evidence.get("report", ""),
                    "log": evidence.get("log", ""),
                    "note": item.get("note", ""),
                }
            )


def append_rejections(state_dir: Path, query: str, rows: Iterable[Dict[str, Any]], reason: str) -> int:
    rejected_rows = [
        gh.rejected_row(
            item,
            query,
            ["fable 5", "web"],
            item.get("reject_reason") or reason,
            details=item.get("details", ""),
        )
        for item in rows
    ]
    return gh.append_unique_csv(state_dir / "rejected.csv", gh.REJECTED_FIELDS, rejected_rows)


def run_request(args: argparse.Namespace) -> Dict[str, Any]:
    spec = parse_request(args.prompt)
    target = args.target or spec["target"]
    workdir = Path(args.workdir)
    cases_dir = workdir / "cases"
    state_dir = workdir / "state"
    workdir.mkdir(parents=True, exist_ok=True)
    if args.clean and workdir.exists():
        shutil.rmtree(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
    candidates, rejected = discover_candidates(args, {**spec, "target": target})
    fresh_candidates, fresh_rejected, skipped_known = gh.filter_unseen_for_hunt(candidates, rejected, state_dir)
    gh.record_search_state(state_dir, args.query or args.prompt, ["fable 5", "web"], fresh_candidates, fresh_rejected)

    manifest: List[Dict[str, Any]] = []
    runtime_rejected: List[Dict[str, Any]] = []
    attempts = 0
    for item in fresh_candidates:
        if len(manifest) >= target:
            break
        attempts += 1
        if args.attempt_limit and attempts > args.attempt_limit:
            break
        case_id = f"c{len(manifest) + 1}"
        case_dir = cases_dir / case_id
        result = build_case(
            case_id=case_id,
            item=item,
            case_dir=case_dir,
            clean=True,
            install=not args.no_install,
            install_timeout=args.install_timeout,
            server_timeout=args.server_timeout,
            max_screenshots=args.max_screenshots,
            min_visual_score=args.min_visual_score,
            allow_local_paths=args.allow_local_paths,
        )
        ready = bool(result.get("verified") and result.get("showcase_ready"))
        if ready or (args.keep_verified_non_showcase and result.get("verified")):
            manifest.append(result)
        else:
            item = dict(item)
            item["reject_reason"] = result.get("note", "not-showcase-ready")
            item["details"] = f"case={case_id}; visual_score={result.get('visual_score', 0)}"
            runtime_rejected.append(item)
            if case_dir.exists():
                shutil.rmtree(case_dir)

    append_rejections(state_dir, args.query or args.prompt, runtime_rejected, "verification-failed")
    write_manifest(cases_dir, manifest)
    summary = {
        "prompt": args.prompt,
        "target": target,
        "produced": len(manifest),
        "workdir": str(workdir),
        "cases_dir": str(cases_dir),
        "manifest_json": str(cases_dir / "manifest.json"),
        "manifest_csv": str(cases_dir / "manifest.csv"),
        "searched_csv": str(state_dir / "searched.csv"),
        "rejected_csv": str(state_dir / "rejected.csv"),
        "skipped_known": skipped_known,
        "attempts": attempts,
        "cases": [item.get("case_id") for item in manifest],
    }
    (workdir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", nargs="?", default="Fable 5 5个 web项目")
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--target", type=int, default=0)
    parser.add_argument("--query", default="")
    parser.add_argument("--fixture", default="")
    parser.add_argument("--per-query", type=int, default=30)
    parser.add_argument("--per-page", type=int, default=50)
    parser.add_argument("--sort", default="stars")
    parser.add_argument("--order", default="desc", choices=["asc", "desc"])
    parser.add_argument("--sleep", type=float, default=2.0)
    parser.add_argument("--token-env", default="GITHUB_TOKEN")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--reject-keyword", action="append", default=["tutorial", "awesome", "guide"])
    parser.add_argument("--attempt-limit", type=int, default=0)
    parser.add_argument("--allow-local-paths", action="store_true")
    parser.add_argument("--no-install", action="store_true")
    parser.add_argument("--install-timeout", type=int, default=180)
    parser.add_argument("--server-timeout", type=int, default=45)
    parser.add_argument("--max-screenshots", type=int, default=3)
    parser.add_argument("--min-visual-score", type=int, default=55)
    parser.add_argument("--keep-verified-non-showcase", action="store_true")
    parser.add_argument("--clean", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = run_request(args)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if summary["produced"] < summary["target"]:
        print(f"only produced {summary['produced']} cases out of target {summary['target']}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
