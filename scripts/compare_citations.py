import os
import glob
import json
import re
import bibtexparser
import google.generativeai as genai
from difflib import SequenceMatcher
from tqdm import tqdm

# ==========================================
# CONFIGURATION
# ==========================================
GEMINI_API_KEY = "AQ.Ab8RN6Ji31FpRqf8AHC-V_dlKMw_maTlkbNqJuhp_AOEdV1gDw"
ALREADY_READ_FILE = "references.bib"
RANKED_DIRS = ["ranked_citations/Rank_5"]
TO_READ_DIR = "citations_to_read"

# Configure Gemini
genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel(
    model_name="gemini-2.5-flash-lite", 
    generation_config={"response_mime_type": "application/json"}
)

def normalize_string(s):
    if not s:
        return ""
    return re.sub(r'[^a-zA-Z0-9]', '', s).lower()

def text_similarity(str1, str2):
    if not str1 or not str2:
        return 0.0
    return SequenceMatcher(None, str1.lower(), str2.lower()).ratio()

def load_bib_file(filepath):
    with open(filepath, 'r', encoding='utf-8') as f:
        parser = bibtexparser.bparser.BibTexParser(common_strings=True)
        parser.ignore_nonstandard_types = True
        parser.homogenize_fields = True
        return bibtexparser.load(f, parser=parser).entries

def load_ranked_citations():
    print("Loading AI-ranked citations from Rank 1 and Rank 2 folders...")
    ranked_entries = []
    
    for directory in RANKED_DIRS:
        if not os.path.exists(directory):
            continue
            
        bib_files = glob.glob(os.path.join(directory, "*.bib"))
        for file in tqdm(bib_files, desc=f"Loading {os.path.basename(directory)}"):
            try:
                ranked_entries.extend(load_bib_file(file))
            except Exception:
                pass 
                
    print(f"Total highly ranked citations loaded: {len(ranked_entries)}")
    return ranked_entries

def ask_ai_if_duplicate(entry_ranked, entry_read):
    prompt = """
    You are an expert academic librarian. I will give you the Title and Abstract of two academic papers.
    They have slightly different text, but they might be the exact same publication.
    
    Determine if Paper A and Paper B are the exact same paper.
    Return a JSON object with a single boolean key "is_duplicate".
    Example: {{"is_duplicate": true}}
    
    Paper A Title: {title_a}
    Paper A Abstract: {abs_a}
    
    Paper B Title: {title_b}
    Paper B Abstract: {abs_b}
    """
    
    formatted_prompt = prompt.format(
        title_a=entry_ranked.get("title", "No Title"),
        abs_a=entry_ranked.get("abstract", "No Abstract"),
        title_b=entry_read.get("title", "No Title"),
        abs_b=entry_read.get("abstract", "No Abstract")
    )
    
    try:
        response = model.generate_content(formatted_prompt)
        result = json.loads(response.text)
        return result.get("is_duplicate", False)
    except Exception as e:
        print(f"\nAI Error during comparison: {e}")
        return False

def main():
    if not os.path.exists(ALREADY_READ_FILE):
        print(f"Error: Exclusion list '{ALREADY_READ_FILE}' not found.")
        return
        
    os.makedirs(TO_READ_DIR, exist_ok=True)
        
    read_entries = load_bib_file(ALREADY_READ_FILE)
    print(f"Loaded {len(read_entries)} citations that you HAVE ALREADY READ.")
    
    ranked_entries = load_ranked_citations()
    
    unread_count = 0
    read_count = 0
    
    print("\nFiltering out read citations...")
    
    for ranked in tqdm(ranked_entries, desc="Processing ranked citations"):
        is_already_read = False
        
        ranked_doi = ranked.get('doi', '').strip().lower()
        ranked_title_norm = normalize_string(ranked.get('title', ''))
        ranked_title_raw = ranked.get('title', '')
        
        for read in read_entries:
            # TIER 1: Exact DOI Match
            read_doi = read.get('doi', '').strip().lower()
            if ranked_doi and read_doi and ranked_doi == read_doi:
                is_already_read = True
                break
                
            # TIER 2: Normalized Title Match
            read_title_norm = normalize_string(read.get('title', ''))
            if ranked_title_norm and read_title_norm and ranked_title_norm == read_title_norm:
                is_already_read = True
                break
                
            # TIER 3: AI Tie-Breaker
            read_title_raw = read.get('title', '')
            sim_score = text_similarity(ranked_title_raw, read_title_raw)
            
            if 0.85 < sim_score < 1.0:
                if ask_ai_if_duplicate(ranked, read):
                    is_already_read = True
                    break

        if is_already_read:
            read_count += 1
        else:
            unread_count += 1
            # Save the unread citation as a .bib file in the new folder
            safe_filename = "".join([c for c in ranked.get("ID", "unknown") if c.isalnum() or c in "_-"]) + ".bib"
            file_path = os.path.join(TO_READ_DIR, safe_filename)
            
            db = bibtexparser.bibdatabase.BibDatabase()
            db.entries = [ranked]
            bibtex_str = bibtexparser.dumps(db)
            
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(bibtex_str)
            
    print("\n" + "="*45)
    print("FILTERING COMPLETE")
    print("="*45)
    print(f"Total Ranked Citations Evaluated : {len(ranked_entries)}")
    print(f"Citations Skipped (Already Read) : {read_count}")
    print(f"NEW Citations Saved to Read      : {unread_count}")
    print(f"-> All new files are located in the '{TO_READ_DIR}' folder.")

if __name__ == "__main__":
    main()