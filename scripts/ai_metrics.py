import os
import re
import sys
import time
import json
import difflib
import subprocess
from pathlib import Path
import pandas as pd
from dotenv import load_dotenv

import lizard
from tree_sitter import Language, Parser
import tree_sitter_java as ts_java
import tree_sitter_javascript as ts_js
import tree_sitter_typescript as ts_ts
import tree_sitter_python as ts_py
import tree_sitter_ruby as ts_rb

from google import genai
from google.genai import types

# =====================================================================
# CONFIGURATION & AUTO-MODEL RESOLUTION
# =====================================================================
load_dotenv()
API_KEY = os.getenv("GEMINI_API_KEY")
if not API_KEY:
    raise ValueError("GEMINI_API_KEY not found in .env file.")

client = genai.Client(api_key=API_KEY)

DATASET_DIR = Path("./conflicts")
OUTPUT_CSV = Path("./ai_human_closeness_evaluation.csv")

def get_working_gemini_model(client_instance: genai.Client) -> str:
    """Verifies and auto-detects which Gemini model is active on the API key."""
    env_model = os.getenv("GEMINI_MODEL")
    candidates = []
    if env_model:
        candidates.append(env_model)
    # Models in order of stability and API availability
    candidates.extend(["gemini-3.5-flash"])

    seen = set()
    unique_candidates = [x for x in candidates if x and not (x in seen or seen.add(x))]

    for model_name in unique_candidates:
        try:
            resp = client_instance.models.generate_content(
                model=model_name,
                contents="test connection, reply OK"
            )
            if resp and resp.text:
                print(f"[GEMINI] Successfully connected to model: '{model_name}'")
                return model_name
        except Exception:
            continue

    fallback = unique_candidates[0] if unique_candidates else "gemini-3.5-flash"
    print(f"[WARN] Connection check failed. Falling back to: '{fallback}'")
    return fallback

MODEL_NAME = get_working_gemini_model(client)

# Pre-compile tree-sitter languages
LANG_JAVA = Language(ts_java.language())
LANG_JS = Language(ts_js.language())
LANG_TS = Language(ts_ts.language_typescript())
LANG_TSX = Language(ts_ts.language_tsx())
LANG_PY = Language(ts_py.language())
LANG_RB = Language(ts_rb.language())

# =====================================================================
# PATH RESOLUTION FOR BOTH DATASET FORMATS
# =====================================================================

def parse_scenario_info(root_path: Path, dataset_dir: Path) -> tuple[str, str]:
    """
    Handles both dataset path types:
    Type 1: dataset/<repo>_<hash>/<safe_file_name>
    Type 2: dataset/<category>/<repo>-<hash1>-<hash2>
    """
    rel = root_path.relative_to(dataset_dir)
    scenario_id = rel.as_posix()
    parts = rel.parts

    # --- Type 1 ---
    if len(parts) >= 2:
        parent_folder = parts[-2]
        if "_" in parent_folder and re.search(r"_[0-9a-fA-F]{7,40}$", parent_folder):
            repo_name = parent_folder.rsplit("_", 1)[0]
            return scenario_id, repo_name

    # --- Type 2 ---
    leaf_folder = parts[-1]
    m_double_hash = re.match(r"^(.*?)-[0-9a-fA-F]{7,40}-[0-9a-fA-F]{7,40}$", leaf_folder)
    if m_double_hash:
        return scenario_id, m_double_hash.group(1)

    m_single_hash = re.match(r"^(.*?)[_-][0-9a-fA-F]{7,40}$", leaf_folder)
    if m_single_hash:
        return scenario_id, m_single_hash.group(1)

    if len(parts) >= 2 and parts[-2].startswith("conflicts-"):
        clean_name = re.sub(r"-[0-9a-fA-F]{7,40}.*$", "", leaf_folder)
        return scenario_id, clean_name

    return scenario_id, parts[0]

def infer_extension(root_path: Path, filename: str) -> str:
    ext = Path(filename).suffix
    if ext:
        return ext
    path_str = str(root_path).lower()
    if "java" in path_str:
        return ".java"
    elif "python" in path_str or ".py" in path_str:
        return ".py"
    elif "ruby" in path_str or ".rb" in path_str:
        return ".rb"
    elif "js" in path_str or "javascript" in path_str:
        return ".js"
    elif "ts" in path_str or "typescript" in path_str:
        return ".ts"
    return ""

def find_file(files: list[str], prefix: str, ext: str) -> str | None:
    if f"{prefix}{ext}" in files:
        return f"{prefix}{ext}"
    if prefix in files:
        return prefix
    for f in files:
        if f.lower() == f"{prefix}{ext}".lower() or f.lower() == prefix.lower():
            return f
    return None

# =====================================================================
# SIMILARITY & AST METRICS
# =====================================================================

def get_safe_ccn(filename: str, code: str, default_val: int = 1) -> int:
    """Safely calculates Cyclomatic Complexity, protecting against lizard parser crashes (e.g. in TSX)."""
    try:
        return lizard.analyze_file.analyze_source_code(filename, code).CCN
    except Exception:
        return default_val

def tokenize_code(code: str) -> list[str]:
    return re.findall(r"[A-Za-z_]\w*|[0-9]+(?:\.[0-9]+)?|[^\s\w]", code)

def get_token_similarity(code_a: str, code_b: str) -> float:
    tokens_a = tokenize_code(code_a)
    tokens_b = tokenize_code(code_b)
    if not tokens_a and not tokens_b:
        return 1.000
    if not tokens_a or not tokens_b:
        return 0.000
    return round(difflib.SequenceMatcher(None, tokens_a, tokens_b).ratio(), 3)

def get_sexp(node) -> str:
    if not node.children:
        return node.type
    return f"({node.type} {' '.join(get_sexp(c) for c in node.children)})"

def get_ast_metrics(code_m: str, code_target: str, ext: str) -> tuple[bool, float, float]:
    lang = None
    if ext == ".java": lang = LANG_JAVA
    elif ext == ".py": lang = LANG_PY
    elif ext == ".rb": lang = LANG_RB
    elif ext == ".ts": lang = LANG_TS
    elif ext == ".js": lang = LANG_JS

    if not lang:
        exact = 1.000 if code_m == code_target else 0.000
        return True, exact, exact

    try:
        parser = Parser(lang)
        t_tree = parser.parse(bytes(code_target, "utf8"))
        m_tree = parser.parse(bytes(code_m, "utf8"))

        if ext == ".js" and (t_tree.root_node.has_error or m_tree.root_node.has_error):
            parser = Parser(LANG_TSX)
            t_tree = parser.parse(bytes(code_target, "utf8"))
            m_tree = parser.parse(bytes(code_m, "utf8"))

        syntax_valid = not t_tree.root_node.has_error
        t_sexp = get_sexp(t_tree.root_node)
        m_sexp = get_sexp(m_tree.root_node)

        ast_eq = 1.000 if t_sexp == m_sexp else 0.000
        ast_sim = round(difflib.SequenceMatcher(None, m_sexp, t_sexp).ratio(), 3)
        return syntax_valid, ast_eq, ast_sim
    except Exception:
        return False, 0.000, 0.000

def get_conflict_zone_similarity(O: str, A: str, B: str, M: str, AI_code: str) -> float:
    tmp_a, tmp_o, tmp_b = "/tmp/conf_A", "/tmp/conf_O", "/tmp/conf_B"
    with open(tmp_a, "w", encoding="utf-8") as f: f.write(A)
    with open(tmp_o, "w", encoding="utf-8") as f: f.write(O)
    with open(tmp_b, "w", encoding="utf-8") as f: f.write(B)

    try:
        proc = subprocess.run(f"git merge-file -p {tmp_a} {tmp_o} {tmp_b}", shell=True, capture_output=True, text=True)
        conf_text = proc.stdout

        conflict_chunks = []
        in_conf = False
        cur_chunk = []
        for line in conf_text.splitlines():
            if line.startswith("<<<<<<<"):
                in_conf = True
                cur_chunk = []
            elif line.startswith(">>>>>>>"):
                in_conf = False
                conflict_chunks.append("\n".join(cur_chunk))
            elif in_conf:
                cur_chunk.append(line)

        if not conflict_chunks:
            diff_m = "\n".join([line[1:] for line in difflib.ndiff(O.splitlines(), M.splitlines()) if line.startswith(("+", "-"))])
            diff_ai = "\n".join([line[1:] for line in difflib.ndiff(O.splitlines(), AI_code.splitlines()) if line.startswith(("+", "-"))])
            return round(difflib.SequenceMatcher(None, diff_m, diff_ai).ratio(), 3)

        diff_human_zone = "\n".join([line for line in difflib.unified_diff(O.splitlines(), M.splitlines()) if not line.startswith("@@")])
        diff_ai_zone = "\n".join([line for line in difflib.unified_diff(O.splitlines(), AI_code.splitlines()) if not line.startswith("@@")])
        return round(difflib.SequenceMatcher(None, diff_human_zone, diff_ai_zone).ratio(), 3)
    except Exception:
        return round(difflib.SequenceMatcher(None, M, AI_code).ratio(), 3)

def ask_llm_closeness(conflict_diff: str, human_code: str, ai_code: str) -> tuple[float, str]:
    """Judges semantic closeness via Gemini with retries and JSON fallback [0.000 to 1.000]."""
    prompt = f"""You are evaluating an AI merge conflict resolution against the human expert resolution (Ground Truth).

CONFLICT CHUNK (A vs B):
{conflict_diff[:2500]}

GROUND TRUTH HUMAN RESOLUTION:
{human_code[:2500]}

AI CANDIDATE RESOLUTION:
{ai_code[:2500]}

Score how closely the AI resolution matches the intent, logic, and behavior of the Human Resolution.
Return a STRICT JSON with exact keys:
{{
  "closeness_score": <float between 0.000 and 1.000, e.g. 0.850>,
  "reason": "<short 1-sentence reason>"
}}"""
    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=MODEL_NAME, contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0
                )
            )
            raw_text = (response.text or "").strip()

            # Clean markdown wrappers if returned
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
                raw_text = re.sub(r"\s*```$", "", raw_text)

            data = json.loads(raw_text)
            score = float(data.get("closeness_score", 0.0))
            reason = str(data.get("reason", "")).replace(",", ";").replace("\n", " ")
            return round(max(0.000, min(1.000, score)), 3), reason

        except json.JSONDecodeError:
            # Fallback regex extraction if JSON was loosely formatted
            score_match = re.search(r'"closeness_score"\s*:\s*([0-9.]+)', raw_text)
            if score_match:
                score = float(score_match.group(1))
                return round(max(0.000, min(1.000, score)), 3), "Parsed via fallback regex"
            return 0.000, "JSON parse failure"

        except Exception as e:
            err_msg = str(e).replace("\n", " ")
            if "429" in err_msg or "resource" in err_msg.lower():
                time.sleep(2 * (attempt + 1))
                continue
            print(f"    [LLM ERROR] {err_msg[:120]}")
            return 0.000, f"LLM error: {err_msg[:80]}"

    return 0.000, "LLM error: max retries reached"

# =====================================================================
# MAIN PIPELINE
# =====================================================================

def main():
    processed_keys = set()

    # Load existing progress (safely ignores old entries where LLM errored so they are re-scored)
    if OUTPUT_CSV.exists():
        df_existing = pd.read_csv(OUTPUT_CSV)
        for _, row in df_existing.iterrows():
            s_id = str(row.get("scenario_id", ""))
            res = str(row.get("resolver_type", ""))
            reason = str(row.get("llm_reason", ""))
            # Do NOT skip if previous attempt had an LLM failure
            if "error" in reason.lower() or "skipped" in reason.lower():
                continue
            processed_keys.add((s_id, res))
        print(f"[INIT] Loaded {len(processed_keys)} valid evaluations. Re-evaluating failed entries...")
    else:
        with open(OUTPUT_CSV, "w", encoding="utf-8") as f:
            f.write(
                "scenario_id,repo,language,resolver_type,"
                "exact_match,token_sim,text_sim,ast_sim,conflict_zone_sim,"
                "llm_semantic_score,overall_closeness,syntax_valid,ccn_delta,llm_reason\n"
            )

    scenarios = []
    for root, _, files in os.walk(DATASET_DIR):
        base_o = next((f for f in files if f == "O" or f.startswith("O.")), None)
        if not base_o:
            continue
        ext = infer_extension(Path(root), base_o)

        file_o = find_file(files, "O", ext)
        file_a = find_file(files, "A", ext)
        file_b = find_file(files, "B", ext)
        file_m = find_file(files, "M", ext)

        if not all([file_o, file_a, file_b, file_m]):
            continue

        ai_candidates = ["AI_M_light", "AI_M_medium", "AI_M_advanced"]
        has_ai = any(find_file(files, ai_name, ext) is not None for ai_name in ai_candidates)
        if not has_ai:
            continue

        scenarios.append((Path(root), ext, file_o, file_a, file_b, file_m))

    print(f"Found {len(scenarios)} valid merge conflict scenarios to evaluate.\n")

    for root_path, ext, file_o, file_a, file_b, file_m in scenarios:
        scenario_id, repo_name = parse_scenario_info(root_path, DATASET_DIR)

        def rdf(name):
            if not name:
                return None
            p = root_path / name
            if not p.exists():
                return None
            return p.read_text(encoding="utf-8", errors="ignore")

        O, A, B, M = rdf(file_o), rdf(file_a), rdf(file_b), rdf(file_m)
        if not all([O, A, B, M]):
            continue

        files_in_dir = os.listdir(root_path)
        targets = {
            "AI_light": rdf(find_file(files_in_dir, "AI_M_light", ext)),
            "AI_medium": rdf(find_file(files_in_dir, "AI_M_medium", ext)),
            "AI_advanced": rdf(find_file(files_in_dir, "AI_M_advanced", ext)),
        }

        conflict_diff = "\n".join(list(difflib.unified_diff(A.splitlines(), B.splitlines()))[:100])
        base_ccn = get_safe_ccn(f"tmp{ext}", M, default_val=1)

        print(f">>> SCENARIO: {scenario_id} [Repo: {repo_name}]")

        for resolver, target_code in targets.items():
            if not target_code:
                continue

            if (scenario_id, resolver) in processed_keys:
                continue

            # 1. Exact Match (1.000 or 0.000)
            is_exact = 1.000 if target_code.strip() == M.strip() else 0.000

            # 2. Token-level similarity (0.000 - 1.000)
            token_sim = get_token_similarity(M, target_code)

            # 3. Text/diff similarity (0.000 - 1.000)
            text_sim = round(difflib.SequenceMatcher(None, M, target_code).ratio(), 3)

            # 4. AST similarity & syntax check (0.000 - 1.000)
            syn_valid, _, ast_sim = get_ast_metrics(M, target_code, ext)

            # 5. Targeted Conflict Zone similarity (0.000 - 1.000)
            conflict_zone_sim = get_conflict_zone_similarity(O, A, B, M, target_code)

            # 6. Complexity delta (safe from lizard parser crashes)
            target_ccn = get_safe_ccn(f"tmp{ext}", target_code, default_val=base_ccn)
            ccn_delta = target_ccn - base_ccn

            # 7. LLM Semantic equivalence (0.000 - 1.000)
            llm_score, llm_reason = ask_llm_closeness(conflict_diff, M, target_code)

            # 8. Overall Closeness Composite (0.000 - 1.000)
            if is_exact == 1.000:
                overall_closeness = 1.000
            else:
                overall_closeness = round(
                    (0.35 * conflict_zone_sim) + (0.25 * token_sim) + (0.20 * ast_sim) + (0.20 * llm_score),
                    3
                )

            row = (
                f"{scenario_id},{repo_name},{ext},{resolver},"
                f"{is_exact:.3f},{token_sim:.3f},{text_sim:.3f},{ast_sim:.3f},{conflict_zone_sim:.3f},"
                f"{llm_score:.3f},{overall_closeness:.3f},{int(syn_valid)},{ccn_delta},\"{llm_reason}\"\n"
            )

            with open(OUTPUT_CSV, "a", encoding="utf-8") as f:
                f.write(row)
            processed_keys.add((scenario_id, resolver))

            print(
                f"  [{resolver:11}] Overall: {overall_closeness:.3f} | "
                f"ConfZone: {conflict_zone_sim:.3f} | Tokens: {token_sim:.3f} | "
                f"AST: {ast_sim:.3f} | LLM: {llm_score:.3f}"
            )

            # Slight delay to respect rate limits
            time.sleep(0.3)

    print(f"\n[DONE] Evaluation complete. Results saved in: {OUTPUT_CSV.resolve()}")

if __name__ == "__main__":
    main()