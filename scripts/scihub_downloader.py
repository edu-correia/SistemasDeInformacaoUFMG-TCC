import os
import glob
import bibtexparser
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

# Configuration
BIB_DIR = "./selected_articles_to_read"              # Directory where your .bib files are located
DOWNLOAD_DIR = "../downloaded_articles"      # Folder where PDFs will be saved
MAX_WAIT_TIME = 5000      # Max time (in milliseconds) to wait for you to solve CAPTCHA

def get_dois_from_bibs(directory):
    """Reads all .bib files in a directory and extracts unique DOIs."""
    dois = set()
    bib_files = glob.glob(os.path.join(directory, "*.bib"))
    
    if not bib_files:
        print("No .bib files found in the directory.")
        return []

    for file in bib_files:
        with open(file, 'r', encoding='utf-8') as bibtex_file:
            bib_database = bibtexparser.load(bibtex_file)
            for entry in bib_database.entries:
                if 'doi' in entry:
                    # Clean DOI just in case it contains the full url
                    doi = entry['doi'].replace('https://doi.org/', '').strip()
                    dois.add(doi)
                    
    return list(dois)

def download_papers(dois):
    """Automates Sci-Hub to download the provided DOIs."""
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)

    with sync_playwright() as p:
        # headless=False opens a visible browser so you can solve the CAPTCHA
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(accept_downloads=True)
        page = context.new_page()

        for doi in dois:
            print(f"\n--- Processing DOI: {doi} ---")
            safe_doi = doi.replace("/", "_")
            filepath = os.path.join(DOWNLOAD_DIR, f"{safe_doi}.pdf")
            
            # Skip if already downloaded
            if os.path.exists(filepath):
                print("PDF already exists. Skipping...")
                continue

            try:
                page.goto("https://sci-hub.red/")

                # Enter DOI into the textarea
                page.fill("textarea#request", doi)

                # Click the open button
                page.click("button[type='submit']")

                # DYNAMIC WAIT: Wait for the PDF embed window to appear.
                # If there's a CAPTCHA, the script waits here for you to solve it.
                # If there's no CAPTCHA, this passes instantly.
                try:
                    print("Waiting for PDF or CAPTCHA resolution...")
                    page.wait_for_selector("#pdf", timeout=MAX_WAIT_TIME)
                except PlaywrightTimeoutError:
                    print("Timeout! Either CAPTCHA wasn't solved in time, or Sci-Hub doesn't have this paper.")
                    continue

                # Once passed, find the actual PDF URL from the embed element
                pdf_element = page.query_selector("#pdf")
                if pdf_element:
                    pdf_url = pdf_element.get_attribute("src")
                    
                    # Fix relative URLs (Sci-hub often uses //domain.com/...)
                    if pdf_url.startswith("//"):
                        pdf_url = "https:" + pdf_url

                    print("PDF located. Downloading...")

                    # Use Playwright's internal request context to download (preserves cookies/bypasses)
                    response = page.request.get(pdf_url)
                    
                    if response.ok:
                        with open(filepath, "wb") as f:
                            f.write(response.body())
                        print(f"SUCCESS: Saved as {filepath}")
                    else:
                        print("Failed to download the PDF file stream.")
                else:
                    print("Could not find the PDF viewer on the page.")

            except Exception as e:
                print(f"An unexpected error occurred: {e}")

        browser.close()
        print("\nAll tasks completed!")

if __name__ == "__main__":
    doi_list = get_dois_from_bibs(BIB_DIR)
    print(f"Found {len(doi_list)} unique DOIs.")
    
    if doi_list:
        download_papers(doi_list)