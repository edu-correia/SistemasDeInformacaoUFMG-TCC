import sys
import os
import json
import glob
import time
import google.generativeai as genai
import bibtexparser
from tqdm import tqdm

# ==========================================
# CONFIGURAÇÃO
# ==========================================
GEMINI_API_KEY = "AQ.Ab8RN6Ji31FpRqf8AHC-V_dlKMw_maTlkbNqJuhp_AOEdV1gDw" # <--- SUBSTITUA PELA SUA CHAVE
INPUT_DIR = "relevant_citations_doing"         # Pasta com os arquivos originais
OUTPUT_DIR = "relevant_citations-better"     # Pasta onde os artigos relevantes serão salvos
PROGRESS_FILE = "filter_progress.jsonl"
BATCH_SIZE = 10                       # Tamanho do lote (50 é ideal para respostas booleanas curtas)

# Configurando o Gemini
genai.configure(api_key=GEMINI_API_KEY)

# Usando o 1.5-flash que é rápido, barato, e globalmente estável
model = genai.GenerativeModel(
    model_name="gemini-2.5-flash-lite",
    generation_config={"response_mime_type": "application/json"}
)

# ==========================================
# PROMPT ESPECIALIZADO (Baseado na Tese)
# ==========================================
SYSTEM_PROMPT = """
You are an expert Software Engineering researcher. I am filtering literature for a thesis specifically on "Source Code Merge Conflicts in Version Control Systems".

I will provide a JSON list of citations (id, title, abstract). You must evaluate EACH citation and determine if it is relevant to my scope.

CRITICAL RULES FOR RELEVANCE (must return `true`):
The article MUST be explicitly about SOURCE CODE version control, collaboration, and merging.
Look for keywords and concepts like: Git, GitHub, Gerrit, SVN, source code branches, pull requests, feature development, code integration, resolving code conflicts, build/test failures after code merge, line/text-based merge, or AST/structured source code merge.

CRITICAL RULES FOR EXCLUSION (must return `false`):
ABSOLUTELY REJECT any article where "merge" or "conflict" refers to anything other than source code. You MUST return `false` for:
- Model merging (e.g., UML, SysML, state machines, architectural models).
- Data merging (e.g., databases, data science, pandas, data integration, sensor fusion).
- Biology, chemistry, physics, or medical merging (e.g., cell merging, DNA, genes).
- Traffic, road, or physical infrastructure merging.
- Corporate mergers and acquisitions.
- Ontology or knowledge graph merging.
- General collaborative writing (e.g., merging Google Docs or Wikipedia text) that is NOT software source code.

If an article is about general collaborative work but does not explicitly touch upon source code version control or code integration, return `false`.

RETURN ONLY A VALID JSON OBJECT mapping the citation ID to a boolean (true if relevant, false if strongly rejected).
Example Output:
{{"citation_id_1": true, "citation_id_2": false, "citation_id_3": true}}
"""

def setup_folders():
    """Cria a pasta de saída."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)

def load_and_deduplicate(input_dir):
    """Lê recursivamente todos os arquivos .bib e remove duplicatas."""
    print("Carregando arquivos BibTeX. Isso pode levar um minuto...")
    all_entries = []
    
    bib_files = glob.glob(os.path.join(input_dir, "**", "*.bib"), recursive=True)
    
    for file in tqdm(bib_files, desc="Analisando arquivos"):
        with open(file, 'r', encoding='utf-8') as bibtex_file:
            parser = bibtexparser.bparser.BibTexParser(common_strings=True)
            parser.ignore_nonstandard_types = True
            parser.homogenize_fields = True
            bib_database = bibtexparser.load(bibtex_file, parser=parser)
            all_entries.extend(bib_database.entries)

    unique_entries = {}
    duplicates_removed = 0
    
    for entry in all_entries:
        unique_key = entry.get('doi', '').strip().lower()
        if not unique_key:
            unique_key = entry.get('title', '').strip().lower()
        if not unique_key:
            unique_key = entry.get('ID')
            
        if unique_key not in unique_entries:
            unique_entries[unique_key] = entry
        else:
            duplicates_removed += 1
            
    print(f"Total de citações encontradas: {len(all_entries)}")
    print(f"Duplicatas removidas: {duplicates_removed}")
    print(f"Citações únicas para processar: {len(unique_entries)}")
    
    return list(unique_entries.values())

def get_processed_ids():
    """Lê o arquivo de progresso para pular o que já foi analisado."""
    processed = {}
    if os.path.exists(PROGRESS_FILE):
        with open(PROGRESS_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                data = json.loads(line)
                processed.update(data)
    return processed

def filter_batch_with_gemini(batch):
    """Envia um lote para o Gemini com retentativas infinitas para Rate Limits."""
    payload = []
    for entry in batch:
        payload.append({
            "id": entry.get("ID"),
            "title": entry.get("title", "No Title"),
            "abstract": entry.get("abstract", "No Abstract")
        })
        
    prompt = SYSTEM_PROMPT + "\n\nInput Data:\n" + json.dumps(payload)
    
    max_retries = 15
    for attempt in range(max_retries):
        try:
            response = model.generate_content(prompt)
            return json.loads(response.text)
        except Exception as e:
            error_msg = str(e)
            if "429" in error_msg or "Quota" in error_msg:
                print(f"\n[Rate Limit] Muito rápido. Pausando por 10 segundos... (Tentativa {attempt + 1}/{max_retries})")
                time.sleep(10)
            elif "json" in error_msg.lower() or "decode" in error_msg.lower():
                print(f"\n[Erro AI] Retorno fora do formato JSON. Tentando de novo... (Tentativa {attempt + 1}/{max_retries})")
                time.sleep(3)
            else:
                print(f"\n[Erro Inesperado] {error_msg}. Pausando 5s...")
                time.sleep(5)
                
    raise Exception("Falha após múltiplas tentativas. Verifique sua cota ou conexão.")

def save_citation(entry):
    """Salva a citação aprovada na pasta final."""
    safe_filename = "".join([c for c in entry.get("ID", "unknown") if c.isalnum() or c in "_-"]) + ".bib"
    file_path = os.path.join(OUTPUT_DIR, safe_filename)
    
    db = bibtexparser.bibdatabase.BibDatabase()
    db.entries = [entry]
    bibtex_str = bibtexparser.dumps(db)
    
    with open(file_path, 'w', encoding='utf-8') as f:
        f.write(bibtex_str)

def main():
    setup_folders()
    
    unique_entries = load_and_deduplicate(INPUT_DIR)
    
    processed_dict = get_processed_ids()
    print(f"Citações já processadas (salvas no log): {len(processed_dict)}")
    
    pending_entries = [e for e in unique_entries if e.get("ID") not in processed_dict]
    print(f"Restam analisar: {len(pending_entries)}")
    
    if len(pending_entries) == 0:
        print("Tudo pronto! Nenhuma citação nova para analisar.")
        return

    batches = [pending_entries[i:i + BATCH_SIZE] for i in range(0, len(pending_entries), BATCH_SIZE)]
    
    MAX_SAFE_API_CALLS = 2500  # Kill Switch (Proteção de Orçamento)
    api_call_counter = 0       
    relevant_count = 0
    discarded_count = 0
    
    print(f"\nIniciando filtragem com IA na pasta '{OUTPUT_DIR}'...")
    
    with open(PROGRESS_FILE, 'a', encoding='utf-8') as progress_file:
        for batch in tqdm(batches, desc="Analisando lotes"):
            
            if api_call_counter >= MAX_SAFE_API_CALLS:
                print(f"\n[KILL SWITCH] Limite de {MAX_SAFE_API_CALLS} chamadas atingido para proteger seu orçamento.")
                sys.exit(1)

            try:
                # Chama a IA
                evaluations = filter_batch_with_gemini(batch)
                api_call_counter += 1 
                
                # Salva no log de progresso para não repetir caso a luz caia
                progress_file.write(json.dumps(evaluations) + "\n")
                progress_file.flush()
                
                # Separa e salva apenas os RELEVANTES
                for entry in batch:
                    c_id = entry.get("ID")
                    if c_id in evaluations:
                        is_relevant = evaluations[c_id]
                        if is_relevant:
                            save_citation(entry)
                            relevant_count += 1
                        else:
                            discarded_count += 1
                    else:
                        print(f"\nAviso: IA ignorou o ID {c_id}")
                
            except Exception as e:
                api_call_counter += 1
                print(f"\nErro fatal no lote: {e}. Pulando para o próximo...")
                time.sleep(3)

    print("\n" + "="*40)
    print("FILTRAGEM CONCLUÍDA")
    print("="*40)
    print(f"Artigos classificados como Relevantes : {relevant_count}")
    print(f"Artigos Descartados (Fora do Escopo)  : {discarded_count}")
    print(f"As citações relevantes estão na pasta : {OUTPUT_DIR}")

if __name__ == "__main__":
    main()