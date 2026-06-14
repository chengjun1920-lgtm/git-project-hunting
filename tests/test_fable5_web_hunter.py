import argparse
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "fable5_web_hunter.py"
spec = importlib.util.spec_from_file_location("fable5_web_hunter", SCRIPT)
fable = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fable)


def run(command, cwd=None):
    return subprocess.run(command, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)


def init_static_repo(path, index):
    path.mkdir(parents=True, exist_ok=True)
    run(["git", "init"], cwd=path)
    run(["git", "config", "user.email", "tester@example.com"], cwd=path)
    run(["git", "config", "user.name", "Tester"], cwd=path)
    (path / "README.md").write_text(f"# Fable 5 Web Project {index}\n\nA Claude Fable 5 interactive web demo.\n", encoding="utf-8")
    (path / "index.html").write_text(
        f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>Fable 5 Web Project {index}</title>
  <style>
    body {{ margin: 0; font-family: Arial, sans-serif; background: #0f172a; color: white; }}
    main {{ min-height: 100vh; display: grid; grid-template-columns: 1fr 1fr; gap: 32px; align-items: center; padding: 48px; }}
    h1 {{ font-size: 54px; margin: 0 0 16px; }}
    button {{ font-size: 20px; padding: 16px 24px; border: 0; background: #22c55e; color: #052e16; cursor: pointer; }}
    canvas {{ width: 100%; height: 420px; background: linear-gradient(135deg, #f97316, #06b6d4); box-shadow: 0 20px 80px #0008; }}
    .tiles {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin-top: 24px; }}
    .tile {{ height: 70px; background: var(--c); }}
  </style>
</head>
<body>
  <main>
    <section>
      <p>Claude Fable 5 interactive web demo</p>
      <h1>Fable 5 Game Dashboard {index}</h1>
      <p>Score: <strong id="score">0</strong> · Level: {index} · Generate, play, and preview a colorful browser project.</p>
      <button onclick="start()">Start Game</button>
      <div class="tiles">
        <div class="tile" style="--c:#ef4444"></div><div class="tile" style="--c:#f59e0b"></div>
        <div class="tile" style="--c:#84cc16"></div><div class="tile" style="--c:#14b8a6"></div>
        <div class="tile" style="--c:#8b5cf6"></div>
      </div>
    </section>
    <canvas id="scene" width="900" height="520"></canvas>
  </main>
  <script>
    const canvas = document.getElementById('scene');
    const ctx = canvas.getContext('2d');
    function paint(offset = 0) {{
      for (let i = 0; i < 90; i++) {{
        ctx.fillStyle = `hsl(${{(i * 23 + offset) % 360}} 85% 55%)`;
        ctx.fillRect((i * 79) % 900, (i * 43) % 520, 72, 38);
      }}
      ctx.fillStyle = 'rgba(255,255,255,.9)';
      ctx.font = '46px Arial';
      ctx.fillText('Fable 5 Web Project {index}', 80, 260);
    }}
    function start() {{
      document.getElementById('score').textContent = String({index} * 100);
      paint({index} * 40);
    }}
    paint();
  </script>
</body>
</html>
""",
        encoding="utf-8",
    )
    run(["git", "add", "."], cwd=path)
    run(["git", "commit", "-m", "initial"], cwd=path)


class Fable5WebHunterTests(unittest.TestCase):
    def test_parse_prompt(self):
        spec = fable.parse_request("Fable 5 5个 web项目")
        self.assertEqual(spec["target"], 5)
        self.assertTrue(spec["wants_fable5"])
        self.assertTrue(spec["wants_web"])

    def test_prompt_builds_five_verified_cases_with_screenshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fixture_items = []
            for index in range(1, 6):
                repo = tmp_path / f"repo-{index}"
                init_static_repo(repo, index)
                fixture_items.append(
                    {
                        "full_name": f"local/fable5-web-project-{index}",
                        "name": f"fable5-web-project-{index}",
                        "description": f"Claude Fable 5 interactive web app demo {index}",
                        "clone_url": str(repo),
                        "html_url": "",
                        "language": "HTML",
                        "topics": ["fable5", "web", "game"],
                    }
                )
            fixture = tmp_path / "fixture.json"
            fixture.write_text(json.dumps({"items": fixture_items}), encoding="utf-8")
            args = argparse.Namespace(
                prompt="Fable 5 5个 web项目",
                workdir=str(tmp_path / "out"),
                target=0,
                query="",
                fixture=str(fixture),
                per_query=10,
                per_page=10,
                sort="stars",
                order="desc",
                sleep=0,
                token_env="GITHUB_TOKEN",
                timeout=5,
                reject_keyword=[],
                attempt_limit=0,
                allow_local_paths=True,
                no_install=True,
                install_timeout=30,
                server_timeout=15,
                max_screenshots=2,
                min_visual_score=55,
                keep_verified_non_showcase=False,
                clean=True,
            )
            summary = fable.run_request(args)
            self.assertEqual(summary["produced"], 5)
            cases_dir = Path(summary["cases_dir"])
            manifest = json.loads((cases_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest), 5)
            for index in range(1, 6):
                case_dir = cases_dir / f"c{index}"
                self.assertTrue((case_dir / "case.json").exists())
                self.assertTrue((case_dir / "evidence" / "screenshot.png").exists())
                self.assertTrue((case_dir / "evidence" / "report.json").exists())
                case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
                self.assertTrue(case["verified"])
                self.assertTrue(case["showcase_ready"])


if __name__ == "__main__":
    unittest.main()
