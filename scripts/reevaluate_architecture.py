import os
import re
import sys
import time
import json
import difflib
import shutil
from pathlib import Path
import pandas as pd
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

# =====================================================================
# CONFIGURAÇÃO E MODELO GEMINI
# =====================================================================
API_KEY = os.getenv("GEMINI_API_KEY")
if not API_KEY:
    raise ValueError("GEMINI_API_KEY não encontrada no arquivo .env!")

client = genai.Client(api_key=API_KEY)

EVAL_CSV = Path("./resolutions_evaluation.csv")
BACKUP_CSV = Path("./resolutions_evaluation_backup.csv")
DATASET_DIRS = [Path("./dataset"), Path("./conflicts")]

def get_working_gemini_model(client_instance: genai.Client) -> str:
    """Verifica e seleciona o modelo Gemini ativo na sua chave."""
    env_model = os.getenv("GEMINI_MODEL")
    candidates = []
    if env_model:
        candidates.append(env_model)
    candidates.extend(["gemini-3.5-flash"])

    seen = set()
    unique = [x for x in candidates if x and not (x in seen or seen.add(x))]

    for m in unique:
        try:
            resp = client_instance.models.generate_content(model=m, contents="ping")
            if resp and resp.text:
                print(f"[GEMINI] Conectado com sucesso ao modelo: '{m}'")
                return m
        except Exception:
            continue

    fallback = unique[0] if unique else "gemini-2.0-flash"
    print(f"[WARN] Usando fallback: '{fallback}'")
    return fallback

MODEL_NAME = get_working_gemini_model(client)

# =====================================================================
# AVALIAÇÃO ARQUITETURAL VIA LLM
# =====================================================================
def ask_architecture_metrics(diff_snippet: str, resolved_code: str) -> dict | None:
    """Submete o conflito e a resolução para julgamento arquitetural."""
    prompt = f"""You are analyzing a merge conflict resolution for an empirical software engineering research study.

DIFF OF CONFLICT (Branch A vs Branch B):
{diff_snippet[:3000]}

RESOLVED CODE:
{resolved_code[:3000]}

Respond in strict JSON with exact keys:
{{
  "llm_judge_score": <float between 0.0 and 1.0>,
  "conflict_layer": <int 1=Textual, 2=Syntactic, 3=Semantic, 4=Behavioral>,
  "ast_location": "<string: Imports, Class, MethodSignature, or MethodBody>",
  "fine_pattern": "<string: EditSameMC, EditSameFd, SameSignatureMC, or Disjoint>",
  "arch_cohesion": <int 1-5, where 5 is highly cohesive>,
  "arch_coupling": <int 1-5, where 1 is low/clean coupling and 5 is tight coupling>,
  "layer_adherence": <int 1-5, where 5 strictly respects architectural layers>
}}"""

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0
                )
            )
            raw = (response.text or "").strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*", "", raw)
                raw = re.sub(r"\s*```$", "", raw)
            data = json.loads(raw)
            return {
                "llm_score": round(float(data.get("llm_judge_score", 0.5)), 3),
                "conf_layer": int(data.get("conflict_layer", 3)),
                "ast_loc": str(data.get("ast_location", "MethodBody")),
                "fine_pat": str(data.get("fine_pattern", "EditSameMC")),
                "arch_coh": int(data.get("arch_cohesion", 3)),
                "arch_coupl": int(data.get("arch_coupling", 3)),
                "layer_adh": int(data.get("layer_adherence", 3))
            }
        except Exception as e:
            err = str(e)
            if "429" in err or "resource" in err.lower():
                time.sleep(2 * (attempt + 1))
                continue
            print(f"    [Erro LLM]: {err[:100]}")
            return None

    return None

# =====================================================================
# LOCALIZADOR DE ARQUIVOS
# =====================================================================
def find_scenario_dir(scenario_id: str) -> Path | None:
    """Busca a pasta do cenário em ./dataset ou ./conflicts."""
    clean_id = scenario_id.strip().replace("\\", "/")

    for base in DATASET_DIRS:
        if not base.exists():
            continue
        p = base / clean_id
        if p.exists() and p.is_dir():
            return p

    # Busca por nome da pasta folha caso haja prefixo diferente
    leaf_name = Path(clean_id).name
    for base in DATASET_DIRS:
        if base.exists():
            for root, dirs, _ in os.walk(base):
                if Path(root).name == leaf_name:
                    return Path(root)
    return None

def get_code_files(scenario_dir: Path, resolver: str) -> tuple[str, str] | None:
    """Lê as branches A e B e o código resolvido específico do resolver."""
    files = os.listdir(scenario_dir)

    # Identifica extensão a partir de A.* ou O.*
    base_file = next((f for f in files if f.startswith("A.") or f.startswith("O.")), None)
    ext = Path(base_file).suffix if base_file else ""

    a_name = f"A{ext}" if f"A{ext}" in files else next((f for f in files if f.startswith("A")), None)
    b_name = f"B{ext}" if f"B{ext}" in files else next((f for f in files if f.startswith("B")), None)

    if not a_name or not b_name:
        return None

    a_text = (scenario_dir / a_name).read_text(encoding="utf-8", errors="ignore")
    b_text = (scenario_dir / b_name).read_text(encoding="utf-8", errors="ignore")
    diff_snippet = "\n".join(list(difflib.unified_diff(a_text.splitlines(), b_text.splitlines()))[:100])

    # Determina o arquivo do resolver
    res_clean = resolver.lower()
    if "human" in res_clean:
        target_name = f"M{ext}" if f"M{ext}" in files else next((f for f in files if f.startswith("M")), None)
    elif "light" in res_clean:
        target_name = f"AI_M_light{ext}" if f"AI_M_light{ext}" in files else "AI_M_light"
    elif "medium" in res_clean:
        target_name = f"AI_M_medium{ext}" if f"AI_M_medium{ext}" in files else "AI_M_medium"
    elif "advanced" in res_clean:
        target_name = f"AI_M_advanced{ext}" if f"AI_M_advanced{ext}" in files else "AI_M_advanced"
    else:
        target_name = None

    if not target_name or not (scenario_dir / target_name).exists():
        return None

    resolved_code = (scenario_dir / target_name).read_text(encoding="utf-8", errors="ignore")
    return diff_snippet, resolved_code

# =====================================================================
# EXECUÇÃO PRINCIPAL
# =====================================================================
def main():
    if not EVAL_CSV.exists():
        print(f"[ERRO] Arquivo {EVAL_CSV} não encontrado.")
        return

    # 1. Backup de Segurança
    print(f"[1/3] Criando backup de segurança em {BACKUP_CSV}...")
    shutil.copy(EVAL_CSV, BACKUP_CSV)

    df = pd.read_csv(EVAL_CSV)
    print(f"[2/3] Total de linhas carregadas: {len(df)}")

    # 2. Identifica quais linhas precisam ser reavaliadas (as que têm notas travadas em 3 e llm_score 0)
    cond_fallback = (
        (df['arch_coh'] == 3) &
        (df['arch_coupl'] == 3) &
        (df['layer_adh'] == 3) &
        (df['llm_score'] == 0.0)
    )

    indices_to_update = df[cond_fallback].index.tolist()
    print(f"      Linhas identificadas com fallback neutro (para corrigir): {len(indices_to_update)}")

    if not indices_to_update:
        print("Todas as linhas já possuem dados de arquitetura variados! Nada a fazer.")
        return

    # 3. Processamento
    print(f"[3/3] Iniciando reavaliação arquitetural via {MODEL_NAME}...\n")
    success_count = 0

    for count, idx in enumerate(indices_to_update, 1):
        row = df.loc[idx]
        scen_id = str(row['scenario_id'])
        resolver = str(row['resolver_type'])

        scen_dir = find_scenario_dir(scen_id)
        if not scen_dir:
            print(f"  [{count}/{len(indices_to_update)}] Pasta não encontrada para: {scen_id}")
            continue

        code_data = get_code_files(scen_dir, resolver)
        if not code_data:
            print(f"  [{count}/{len(indices_to_update)}] Arquivos de código ausentes: {scen_id} ({resolver})")
            continue

        diff_snippet, resolved_code = code_data
        metrics = ask_architecture_metrics(diff_snippet, resolved_code)

        if metrics:
            df.at[idx, 'llm_score'] = metrics['llm_score']
            df.at[idx, 'conf_layer'] = metrics['conf_layer']
            df.at[idx, 'ast_loc'] = metrics['ast_loc']
            df.at[idx, 'fine_pat'] = metrics['fine_pat']
            df.at[idx, 'arch_coh'] = metrics['arch_coh']
            df.at[idx, 'arch_coupl'] = metrics['arch_coupl']
            df.at[idx, 'layer_adh'] = metrics['layer_adh']

            success_count += 1
            print(f"  [{count}/{len(indices_to_update)}] OK: {scen_id[:35]}... ({resolver}) -> Coesão:{metrics['arch_coh']} Acoplam:{metrics['arch_coupl']} Score:{metrics['llm_score']}")

            # Salva periodicamente a cada 5 cenários para evitar perda de dados
            if success_count % 5 == 0:
                df.to_csv(EVAL_CSV, index=False)

        # Pequeno delay para respeitar o limite de requisições da API
        time.sleep(0.3)

    # Salvamento final
    df.to_csv(EVAL_CSV, index=False)
    print(f"\n[CONCLUÍDO] {success_count} avaliações arquiteturais salvas com sucesso em {EVAL_CSV}!")
    print("Agora você pode rodar 'python generate_poster_charts.py' novamente para gerar o Gráfico 4.")

if __name__ == "__main__":
    main()