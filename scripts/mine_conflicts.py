import os
import subprocess
import shutil
from pathlib import Path

# --- CONFIGURATION ---
# Change these variables based on the language you are mining!

# JavaScript Example:
# REPO_URL = "https://github.com/validatorjs/validator.js.git"
# REPO_NAME = "validatorjs"
# TARGET_EXTENSIONS = ('.js', '.jsx', '.ts', '.tsx')

# Java Example:
REPO_URL = "https://github.com/javaparser/javaparser.git"
REPO_NAME = "javaparser"
TARGET_EXTENSIONS = ('.java', '.kt')

# Python Example:
# REPO_URL = "https://github.com/pytest-dev/pytest.git"
# REPO_NAME = "pytest"
# TARGET_EXTENSIONS = ('.py', '.pyi')

# Ruby Example:
# REPO_URL = "https://github.com/CocoaPods/CocoaPods.git"
# REPO_NAME = "CocoaPods"
# TARGET_EXTENSIONS = ('.rb',)

# Clojure Example:
# REPO_URL = "https://github.com/weavejester/medley.git"
# REPO_NAME = "medley"
# TARGET_EXTENSIONS = ('.clj', '.cljs') 

SINCE_DATE = "2018-01-01" 
OUTPUT_DIR = Path("./dataset")

def run_git_shell(command, cwd, check=False):
    """Runs a git command in the shell."""
    result = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise Exception(f"Git command failed: {command}\n{result.stderr}")
    return result

def get_file_content(repo_dir, commit_hash, file_path):
    """Safely extracts the content of a file at a specific commit."""
    cmd = ["git", "show", f"{commit_hash}:{file_path}"]
    result = subprocess.run(cmd, cwd=repo_dir, capture_output=True, text=True)
    
    if result.returncode == 0:
        return result.stdout
    return None

def mine_repository():
    repo_dir = Path(f"./{REPO_NAME}")
    
    # 1. Clone the repo if we don't have it
    if not repo_dir.exists():
        print(f"Cloning {REPO_URL}...")
        run_git_shell(f"git clone {REPO_URL} {repo_dir.name}", cwd=".", check=True)

    # 2. Get all merge commits since the date
    print(f"Fetching merge commits since {SINCE_DATE}...")
    log_cmd = f'git log --merges --since="{SINCE_DATE}" --format="%H %P"'
    log_result = run_git_shell(log_cmd, cwd=repo_dir, check=True)
    
    merge_commits = []
    for line in log_result.stdout.strip().split('\n'):
        if not line: continue
        parts = line.split()
        if len(parts) >= 3:
            merge_commits.append({
                'M': parts[0],
                'A': parts[1],
                'B': parts[2]
            })

    print(f"Found {len(merge_commits)} merge commits. Simulating merges to find conflicts...\n")

    conflict_count = 0

    for idx, commit in enumerate(merge_commits):
        M, A, B = commit['M'], commit['A'], commit['B']
        
        try:
            # 3. Clean and Checkout Parent A
            run_git_shell("git reset --hard", cwd=repo_dir) 
            run_git_shell("git clean -fd", cwd=repo_dir)
            run_git_shell(f"git checkout --detach {A}", cwd=repo_dir)
            
            # 4. Simulate the merge with Parent B
            merge_result = run_git_shell(f"git merge {B}", cwd=repo_dir)
            
            # If exit code is not 0, a conflict occurred
            if merge_result.returncode != 0:
                # ---> FIX: Safely check for merge-base without check=True <---
                base_result = run_git_shell(f"git merge-base {A} {B}", cwd=repo_dir)
                
                # If no common ancestor exists (orphan branch), skip it!
                if base_result.returncode != 0 or not base_result.stdout.strip():
                    run_git_shell("git merge --abort", cwd=repo_dir)
                    continue

                O = base_result.stdout.strip().split('\n')[0]
                
                unmerged_result = run_git_shell("git diff --name-only --diff-filter=U", cwd=repo_dir)
                conflicting_files = unmerged_result.stdout.strip().split('\n')
                
                for file_path in conflicting_files:
                    if not file_path: continue
                    if not file_path.endswith(TARGET_EXTENSIONS): continue 
                    
                    ext = Path(file_path).suffix
                    scenario_dir = OUTPUT_DIR / f"{REPO_NAME}_{M}" / file_path.replace("/", "_")
                    scenario_dir.mkdir(parents=True, exist_ok=True)
                    
                    files_to_extract = {
                        f'O{ext}': O,
                        f'A{ext}': A,
                        f'B{ext}': B,
                        f'M{ext}': M 
                    }
                    
                    extracted_count = 0
                    for filename, hash_id in files_to_extract.items():
                        content = get_file_content(repo_dir, hash_id, file_path)
                        if content is not None:
                            with open(scenario_dir / filename, "w", encoding="utf-8") as f:
                                f.write(content)
                            extracted_count += 1
                    
                    if extracted_count == 4:
                        conflict_count += 1
                        print(f"[{conflict_count}] Extracted conflict: {file_path} from merge {M[:8]}")
                    else:
                        shutil.rmtree(scenario_dir)

                # Abort the merge to clean working tree
                run_git_shell("git merge --abort", cwd=repo_dir)

        except Exception as e:
            # If any unexpected error occurs, clean up and keep going!
            run_git_shell("git merge --abort", cwd=repo_dir)
            run_git_shell("git reset --hard", cwd=repo_dir)
            continue

    print(f"\nDone! Extracted {conflict_count} perfect conflicting files to the dataset folder.")

if __name__ == "__main__":
    OUTPUT_DIR.mkdir(exist_ok=True)
    mine_repository()