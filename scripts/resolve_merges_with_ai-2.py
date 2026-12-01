import os
import json
import random
import difflib
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

# --- CONFIGURATION & CLIENT INITIALIZATION ---
CONFLICTS_DIR = Path("./conflicts/conflicts-clj")

API_KEY_LIGHT = os.getenv("GEMINI_API_KEY_LIGHT") or os.getenv("GEMINI_API_KEY")
API_KEY_MEDIUM = os.getenv("GEMINI_API_KEY_MEDIUM") or os.getenv("GEMINI_API_KEY")
API_KEY_ADVANCED = os.getenv("GEMINI_API_KEY_ADVANCED") or os.getenv("GEMINI_API_KEY")

if not any([API_KEY_LIGHT, API_KEY_MEDIUM, API_KEY_ADVANCED]):
    raise ValueError("No Gemini API keys found. Please check your .env file.")

client_light = genai.Client(api_key=API_KEY_LIGHT)
client_medium = genai.Client(api_key=API_KEY_MEDIUM)
client_advanced = genai.Client(api_key=API_KEY_ADVANCED)

# Set to None to process all repos, or provide a tuple of prefixes, e.g. ("aleph", "aws-sdk")
TARGET_REPO_PREFIXES = None

# If True, processes conflict folders in random order across all categories
SHUFFLE_SCENARIOS = True

MODEL_LIGHT = "gemini-3.5-flash-lite"
MODEL_MEDIUM = "gemini-3.8-flash"
MODEL_ADVANCED = "gemini-3.8-flash"

TIERS = [
    {
        "name": "light",
        "client": client_light,
        "model": MODEL_LIGHT,
        "config": types.GenerateContentConfig(temperature=0.0)
    },
    {
        "name": "medium",
        "client": client_medium,
        "model": MODEL_MEDIUM,
        "config": types.GenerateContentConfig(temperature=0.0)
    },
    {
        "name": "advanced",
        "client": client_advanced,
        "model": MODEL_ADVANCED,
        "config": types.GenerateContentConfig(
            temperature=0.0,
            thinking_config=types.ThinkingConfig(thinking_budget=2048)
        )
    }
]


def compute_unified_diff(base_text: str, branch_text: str, from_label: str, to_label: str) -> str:
    """Generates a standard Git-style unified diff using Python's built-in difflib."""
    base_lines = base_text.splitlines(keepends=True)
    branch_lines = branch_text.splitlines(keepends=True)
    
    diff = difflib.unified_diff(
        base_lines,
        branch_lines,
        fromfile=from_label,
        tofile=to_label,
        n=3
    )
    return "".join(diff)


def clean_code_block(text: str) -> str:
    """Strips markdown code fences if generated."""
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1:]
    if text.endswith("```"):
        text = text[:-3].rstrip()
    return text


def build_diff_merge_prompt(o_full: str, diff_a: str, diff_b: str, file_name: str) -> str:
    """Constructs the prompt using Full Base + Unified Diffs for Branch A and B."""
    return f"""You are an expert version control system and senior software engineer.
Your task is to perform a 3-way merge by applying changes from two concurrent branches (Branch A and Branch B) onto the original Base file.

Target File: {file_name}

=== ORIGINAL BASE FILE (Common Ancestor) ===
{o_full}

=== UNIFIED DIFF: BASE -> BRANCH A (Ours) ===
```diff
{diff_a}
```

=== UNIFIED DIFF: BASE -> BRANCH B (Theirs) ===
```diff
{diff_b}
```

=== TASK INSTRUCTIONS ===
1. Analyze the two diffs to determine what each branch modified relative to the Base file.
   - One branch may contain structural/architectural refactorings (e.g., extracted methods, renamed variables, style changes).
   - The other branch may contain logical modifications or new features.
2. Synthesize both branches cleanly onto the Base file.
3. If structural refactoring occurred, adapt any concurrent logical edits to the new structure.
4. CRITICAL: Output ONLY the complete, raw, updated source code for the entire resolved file. Do NOT use markdown fences (no ```), do not add explanations, and do not output diffs. Output the final file code only.
"""


def process_conflicts():
    target_dir = CONFLICTS_DIR if CONFLICTS_DIR.exists() else Path("./dataset")
    if not target_dir.exists():
        print(f"[Error] Directory '{target_dir}' does not exist.")
        return

    print(f"Scanning for conflict scenarios in: {target_dir.resolve()}...")

    # Step 1: Discover all valid scenario directories
    scenarios = []
    for root, dirs, files in os.walk(target_dir):
        scenario_dir = Path(root)

        # Detect O.<ext> and get extension
        o_file = next((f for f in files if f.startswith("O.")), None)
        if not o_file:
            continue

        ext = Path(o_file).suffix
        a_file = f"A{ext}" if f"A{ext}" in files else next((f for f in files if f.startswith("A.")), None)
        b_file = f"B{ext}" if f"B{ext}" in files else next((f for f in files if f.startswith("B.")), None)
        m_file = f"M{ext}" if f"M{ext}" in files else next((f for f in files if f.startswith("M.")), None)

        if not (a_file and b_file and m_file and o_file):
            continue

        scenario_slug = scenario_dir.name
        category = scenario_dir.parent.name

        if TARGET_REPO_PREFIXES:
            if not any(scenario_slug.startswith(prefix) for prefix in TARGET_REPO_PREFIXES):
                continue

        scenarios.append({
            "dir": scenario_dir,
            "ext": ext,
            "category": category,
            "slug": scenario_slug,
            "files": {"o": o_file, "a": a_file, "b": b_file, "m": m_file}
        })

    total_scenarios = len(scenarios)
    print(f"Found {total_scenarios} total conflict scenarios.")

    # Step 2: Randomize order if enabled
    if SHUFFLE_SCENARIOS:
        print("Randomizing scenario execution order across all categories...\n")
        random.shuffle(scenarios)
    else:
        print("Processing scenarios sequentially...\n")

    processed_count = 0

    # Step 3: Process scenarios
    for item in scenarios:
        scenario_dir = item["dir"]
        ext = item["ext"]
        scenario_id = f"{item['category']}/{item['slug']}"
        f_map = item["files"]

        # Check skip conditions: Skip if all 3 tiers already generated
        light_out = scenario_dir / f"AI_M_light{ext}"
        medium_out = scenario_dir / f"AI_M_medium{ext}"
        advanced_out = scenario_dir / f"AI_M_advanced{ext}"

        if light_out.exists() and medium_out.exists() and advanced_out.exists():
            continue

        print(f"\n==========================================")
        print(f"Scenario: {scenario_id} [{ext}]")

        with open(scenario_dir / f_map["o"], "r", encoding="utf-8", errors="ignore") as f:
            o_code = f.read()
        with open(scenario_dir / f_map["a"], "r", encoding="utf-8", errors="ignore") as f:
            a_code = f.read()
        with open(scenario_dir / f_map["b"], "r", encoding="utf-8", errors="ignore") as f:
            b_code = f.read()
        with open(scenario_dir / f_map["m"], "r", encoding="utf-8", errors="ignore") as f:
            m_code = f.read()

        # Step 4: Compute Unified Diffs
        print("  -> Computing unified diffs (Base vs A, Base vs B)...")
        diff_a = compute_unified_diff(o_code, a_code, f"base/{f_map['o']}", f"branch_A/{f_map['a']}")
        diff_b = compute_unified_diff(o_code, b_code, f"base/{f_map['o']}", f"branch_B/{f_map['b']}")

        if not diff_a:
            diff_a = "# No modifications in Branch A relative to Base."
        if not diff_b:
            diff_b = "# No modifications in Branch B relative to Base."

        # Step 5: Generate Resolutions across missing tiers
        prompt = build_diff_merge_prompt(o_code, diff_a, diff_b, f"{item['slug']}{ext}")

        for tier in TIERS:
            target_path = scenario_dir / f"AI_M_{tier['name']}{ext}"
            if target_path.exists():
                print(f"  -> {tier['name'].upper()} already exists. Skipping.")
                continue

            print(f"  -> Generating resolution with {tier['name'].upper()} ({tier['model']})...")
            try:
                response = tier["client"].models.generate_content(
                    model=tier["model"],
                    contents=prompt,
                    config=tier["config"]
                )
                clean_code = clean_code_block(response.text)
                with open(target_path, "w", encoding="utf-8") as f:
                    f.write(clean_code)
                print(f"     Saved to: {target_path.name}")
            except Exception as e:
                print(f"     [Error generating {tier['name']}]: {e}")

        processed_count += 1

    print(f"\n==========================================")
    print(f"Done! {processed_count} scenarios processed.")


if __name__ == "__main__":
    process_conflicts()