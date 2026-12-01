import os
import json
import difflib
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

# --- CONFIGURATION & CLIENT INITIALIZATION ---
DATASET_DIR = Path("./dataset")

API_KEY_LIGHT = os.getenv("GEMINI_API_KEY_LIGHT") or os.getenv("GEMINI_API_KEY")
API_KEY_MEDIUM = os.getenv("GEMINI_API_KEY_MEDIUM") or os.getenv("GEMINI_API_KEY")
API_KEY_ADVANCED = os.getenv("GEMINI_API_KEY_ADVANCED") or os.getenv("GEMINI_API_KEY")

if not any([API_KEY_LIGHT, API_KEY_MEDIUM, API_KEY_ADVANCED]):
    raise ValueError("No Gemini API keys found. Please check your .env file.")

client_light = genai.Client(api_key=API_KEY_LIGHT)
client_medium = genai.Client(api_key=API_KEY_MEDIUM)
client_advanced = genai.Client(api_key=API_KEY_ADVANCED)

TARGET_REPO_PREFIXES = (
    # 10 Medium/Utility gems
    "ruby-jwt",
    "rack",
    "i18n",
    "dry-validation",
    "rouge",
    "parser",
    "rspec-expectations",
    "simplecov",
    "vcr",
    "dotenv",
    
    # High-yield / Multi-contributor repos
    "jekyll",
    "fastlane",
    "cocoapods",
    "CocoaPods",
    "discourse",
    "javaparser"
)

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
        n=3  # Standard 3 lines of context around changes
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


def is_testable_scenario(file_path_identifier: str, full_file_content: str) -> tuple[bool, str]:
    """
    Evaluates whether the file can be verified by automated unit tests.
    Now receives the FULL file content (no truncation).
    """
    prompt = f"""You are a static analysis evaluator for an empirical software engineering research study.
Evaluate whether the following file is suitable for automated verification using UNIT TESTS in its repository.

File Identifier: {file_path_identifier}

Full File Content:

{full_file_content}

Evaluation Rules:
1. Is it a test file (e.g., *Test.java, *_spec.rb, *.spec.js, test_*.py, etc.)? -> YES
2. Is it a pure logic class, algorithm, or utility module with functions/methods that unit tests can execute? -> YES
3. Is it an untestable asset (pure interfaces/type declarations only, static configuration, build script, documentation)? -> NO

Respond in strict JSON format:
{{
  "testable": true,
  "reason": "short explanation"
}}
"""
    try:
        response = client_light.models.generate_content(
            model=MODEL_LIGHT,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0
            )
        )
        data = json.loads(response.text)
        return data.get("testable", False), data.get("reason", "")
    except Exception as e:
        print(f"    [Pre-screening Error]: {e}")
        return True, "Defaulted to testable due to check exception."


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

=== UNIFIED DIFF: BASE -> BRANCH B (Theirs) ===

{diff_b}

=== TASK INSTRUCTIONS ===

    Analyze the two diffs to determine what each branch modified relative to the Base file.

        One branch may contain structural/architectural refactorings (e.g., extracted methods, renamed variables, style changes).

        The other branch may contain logical modifications or new features.

    Synthesize both branches cleanly onto the Base file.

    If structural refactoring occurred, adapt any concurrent logical edits to the new structure.

    CRITICAL: Output ONLY the complete, raw, updated source code for the entire resolved file. Do NOT use markdown fences (no ```), do not add explanations, and do not output diffs. Output the final file code only.
    """

def process_dataset():
    processed_count = 0
    skipped_count = 0

    for root, dirs, files in os.walk(DATASET_DIR):
        o_file = next((f for f in files if f.startswith("O.")), None)
        a_file = next((f for f in files if f.startswith("A.")), None)
        b_file = next((f for f in files if f.startswith("B.")), None)
        m_file = next((f for f in files if f.startswith("M.")), None)

        if not (o_file and a_file and b_file and m_file):
            continue

        scenario_dir = Path(root)

        repo_folder_name = scenario_dir.parent.name  # e.g., "axios_253e3ad0"

        # --- REPO FILTER CHECK ---
        # Skip any folder (like "prettier_...") that doesn't match your target list
        if not repo_folder_name.startswith(TARGET_REPO_PREFIXES):
            continue

        ext = Path(o_file).suffix
        scenario_id = scenario_dir.name

        print(f"\n==========================================")
        print(f"Scenario: {scenario_dir.parent.name} / {scenario_id}")

        skipped_marker = scenario_dir / "SKIPPED_UNTESTABLE.txt"
        light_out = scenario_dir / f"AI_M_light{ext}"
        medium_out = scenario_dir / f"AI_M_medium{ext}"
        advanced_out = scenario_dir / f"AI_M_advanced{ext}"

        if skipped_marker.exists():
            print("  -> Previously marked as untestable. Skipping.")
            continue

        if light_out.exists() and medium_out.exists() and advanced_out.exists():
            print("  -> Already processed all 3 tiers. Skipping.")
            continue

        with open(scenario_dir / o_file, "r", encoding="utf-8", errors="ignore") as f:
            o_code = f.read()
        with open(scenario_dir / a_file, "r", encoding="utf-8", errors="ignore") as f:
            a_code = f.read()
        with open(scenario_dir / b_file, "r", encoding="utf-8", errors="ignore") as f:
            b_code = f.read()
        with open(scenario_dir / m_file, "r", encoding="utf-8", errors="ignore") as f:
            m_code = f.read()

        # Step 1: Pre-screening (full file, no truncation)
        print("  -> Running testability evaluation with Light model (Full file)...")
        testable, reason = is_testable_scenario(scenario_id, m_code)

        if not testable:
            print(f"  [SKIPPED] Untestable: {reason}")
            with open(scenario_dir / "SKIPPED_UNTESTABLE.txt", "w", encoding="utf-8") as f:
                f.write(reason)
            skipped_count += 1
            continue

        print(f"  [APPROVED] Testable: {reason}")

        # Step 2: Compute Git-style Unified Diffs
        print("  -> Computing unified diffs (Base vs A, Base vs B)...")
        diff_a = compute_unified_diff(o_code, a_code, f"base/{o_file}", f"branch_A/{a_file}")
        diff_b = compute_unified_diff(o_code, b_code, f"base/{o_file}", f"branch_B/{b_file}")

        # Fallback if a branch made zero textual diffs (rare)
        if not diff_a:
            diff_a = "# No modifications in Branch A relative to Base."
        if not diff_b:
            diff_b = "# No modifications in Branch B relative to Base."

        # Step 3: Build Prompt and Generate Resolutions across all 3 tiers
        prompt = build_diff_merge_prompt(o_code, diff_a, diff_b, scenario_id)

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
        print(f"Done! {processed_count} testable scenarios processed, {skipped_count} skipped.")

if __name__ == "__main__":
    process_dataset()