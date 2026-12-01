import os
import sys
import shutil
import subprocess
from pathlib import Path

# =====================================================================
# CONFIGURATION
# =====================================================================
SINCE_DATE = "2019-01-01"
OUTPUT_DIR = Path("./dataset")

# Repositories filtered from Gustavo Vale's benchmark (Exclusion Filter: -)
REPOSITORIES = [
    # --- Python Repositories (pytest) ---
    {"name": "flask", "url": "https://github.com/pallets/flask.git", "extensions": (".py",)},
    {"name": "click", "url": "https://github.com/pallets/click.git", "extensions": (".py",)},
    {"name": "requests", "url": "https://github.com/psf/requests.git", "extensions": (".py",)},
    {"name": "marshmallow", "url": "https://github.com/marshmallow-code/marshmallow.git", "extensions": (".py",)},
    {"name": "thefuck", "url": "https://github.com/nvbn/thefuck.git", "extensions": (".py",)},
    {"name": "httpie", "url": "https://github.com/httpie/httpie.git", "extensions": (".py",)},
    {"name": "thealgorithms-python", "url": "https://github.com/TheAlgorithms/Python.git", "extensions": (".py",)},
    {"name": "youtube-dl", "url": "https://github.com/ytdl-org/youtube-dl.git", "extensions": (".py",)},
    {"name": "ansible", "url": "https://github.com/ansible/ansible.git", "extensions": (".py",)},

    # --- JavaScript / TypeScript Repositories (jest / mocha) ---
    {"name": "validatorjs", "url": "https://github.com/validatorjs/validator.js.git", "extensions": (".js", ".ts")},
    {"name": "express", "url": "https://github.com/expressjs/express.git", "extensions": (".js",)},
    {"name": "axios", "url": "https://github.com/axios/axios.git", "extensions": (".js", ".ts")},
    {"name": "redux", "url": "https://github.com/reduxjs/redux.git", "extensions": (".js", ".ts")},
    {"name": "lodash", "url": "https://github.com/lodash/lodash.git", "extensions": (".js",)},
    {"name": "moment", "url": "https://github.com/moment/moment.git", "extensions": (".js",)},
    {"name": "json-server", "url": "https://github.com/typicode/json-server.git", "extensions": (".js",)},
    {"name": "chartjs", "url": "https://github.com/chartjs/Chart.js.git", "extensions": (".js", ".ts")},
    {"name": "react-router", "url": "https://github.com/remix-run/react-router.git", "extensions": (".js", ".ts", ".tsx")},
    {"name": "socketio", "url": "https://github.com/socketio/socket.io.git", "extensions": (".js", ".ts")},
    {"name": "d3", "url": "https://github.com/d3/d3.git", "extensions": (".js",)},
    {"name": "jquery", "url": "https://github.com/jquery/jquery.git", "extensions": (".js",)},
    {"name": "yarn", "url": "https://github.com/yarnpkg/yarn.git", "extensions": (".js",)},
    {"name": "30-seconds-of-code", "url": "https://github.com/30-seconds/30-seconds-of-code.git", "extensions": (".js",)},
]

# =====================================================================
# HELPER FUNCTIONS
# =====================================================================

def run_cmd(cmd: list[str] | str, cwd: Path, shell: bool = False) -> tuple[int, str, str]:
    proc = subprocess.run(cmd, cwd=cwd, shell=shell, capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr

def get_file_content(repo_dir: Path, commit_hash: str, file_path: str) -> str | None:
    """Extracts raw content of a file at a specific commit without checkouts."""
    ret, out, _ = run_cmd(["git", "show", f"{commit_hash}:{file_path}"], cwd=repo_dir)
    return out if ret == 0 else None

def find_conflicting_files_in_memory(repo_dir: Path, A: str, B: str) -> list[str]:
    """
    Simulates a merge in memory using `git merge-tree` (Git 2.38+) or fallback.
    Returns list of conflicted file paths without touching the disk working tree.
    """
    ret, out, _ = run_cmd(["git", "merge-tree", "--write-tree", "--messages", A, B], cwd=repo_dir)
    if ret != 0:
        conflicts = set()
        for line in out.splitlines():
            if "CONFLICT" in line and " in " in line:
                part = line.split(" in ")[-1].strip()
                conflicts.add(part)
        if conflicts:
            return list(conflicts)

    # Fallback for older git versions
    run_cmd(["git", "reset", "--hard"], cwd=repo_dir)
    run_cmd(["git", "clean", "-fd"], cwd=repo_dir)
    run_cmd(["git", "checkout", "--detach", A], cwd=repo_dir)
    ret_merge, _, _ = run_cmd(["git", "merge", "--no-commit", "--no-ff", B], cwd=repo_dir)
    
    conflicted_files = []
    if ret_merge != 0:
        _, diff_out, _ = run_cmd(["git", "diff", "--name-only", "--diff-filter=U"], cwd=repo_dir)
        conflicted_files = [f.strip() for f in diff_out.splitlines() if f.strip()]
        run_cmd(["git", "merge", "--abort"], cwd=repo_dir)

    return conflicted_files

# =====================================================================
# MINING LOGIC
# =====================================================================

def mine_repo(repo_cfg: dict):
    repo_name = repo_cfg["name"]
    repo_url = repo_cfg["url"]
    extensions = repo_cfg["extensions"]
    repo_dir = Path(f"./{repo_name}")

    print(f"\n========================================================")
    print(f"[{repo_name.upper()}] Starting mining process...")

    # 1. Clone repository if not present
    if not repo_dir.exists():
        print(f"Cloning {repo_url} into {repo_dir}...")
        ret, _, err = run_cmd(["git", "clone", "--filter=blob:none", repo_url, str(repo_dir)], cwd=Path("."))
        if ret != 0:
            print(f"[Error] Failed to clone {repo_url}: {err}")
            return

    # 2. Collect 3-way merge commits
    print(f"Searching merge commits since {SINCE_DATE}...")
    log_cmd = f'git log --merges --since="{SINCE_DATE}" --format="%H %P"'
    ret, out, err = run_cmd(log_cmd, cwd=repo_dir, shell=True)
    if ret != 0:
        print(f"[Error] Could not fetch git log: {err}")
        return

    merge_commits = []
    for line in out.splitlines():
        parts = line.strip().split()
        if len(parts) >= 3:
            merge_commits.append({"M": parts[0], "A": parts[1], "B": parts[2]})

    print(f"Found {len(merge_commits)} merge commits. Simulating conflicts...")

    conflict_count = 0

    for idx, c in enumerate(merge_commits):
        M, A, B = c["M"], c["A"], c["B"]

        # Find merge base
        ret, base_out, _ = run_cmd(["git", "merge-base", A, B], cwd=repo_dir)
        if ret != 0 or not base_out.strip():
            continue
        O = base_out.strip().splitlines()[0]

        # In-memory conflict detection
        conflicted_files = find_conflicting_files_in_memory(repo_dir, A, B)
        if not conflicted_files:
            continue

        for file_path in conflicted_files:
            if not file_path.endswith(extensions):
                continue

            ext = Path(file_path).suffix
            safe_file_name = file_path.replace("/", "_")
            scenario_dir = OUTPUT_DIR / f"{repo_name}_{M}" / safe_file_name

            if scenario_dir.exists() and (scenario_dir / f"M{ext}").exists():
                continue

            o_text = get_file_content(repo_dir, O, file_path)
            a_text = get_file_content(repo_dir, A, file_path)
            b_text = get_file_content(repo_dir, B, file_path)
            m_text = get_file_content(repo_dir, M, file_path)

            if all([o_text, a_text, b_text, m_text]):
                scenario_dir.mkdir(parents=True, exist_ok=True)
                (scenario_dir / f"O{ext}").write_text(o_text, encoding="utf-8", errors="ignore")
                (scenario_dir / f"A{ext}").write_text(a_text, encoding="utf-8", errors="ignore")
                (scenario_dir / f"B{ext}").write_text(b_text, encoding="utf-8", errors="ignore")
                (scenario_dir / f"M{ext}").write_text(m_text, encoding="utf-8", errors="ignore")

                conflict_count += 1
                print(f"  [{conflict_count:02d}] Extracted: {file_path} from merge {M[:8]}")

    print(f"[{repo_name.upper()}] Done! Mined {conflict_count} conflicting file scenarios.")

def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for repo in REPOSITORIES:
        mine_repo(repo)

if __name__ == "__main__":
    main()