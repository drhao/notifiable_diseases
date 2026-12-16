"""
pdf_fetcher.py - Functions for fetching disease links and PDF content from Taiwan CDC website.
Saves PDFs locally and extracts disease category from page structure.
"""
import re
import logging
from bs4 import BeautifulSoup
from urllib.parse import urljoin

from cdc_common import BASE_URL, fetch, download_pdf, sniff_document_kind

logger = logging.getLogger(__name__)

TARGET_URL = "https://www.cdc.gov.tw/Category/DiseaseDefine/ZW54U0FpVVhpVGR3UkViWm8rQkNwUT09"
PDF_DIR = "pdfs"


def fetch_disease_links():
    """
    Fetch all disease links from the main CDC page.
    Extracts disease category from page structure.
    Returns list of dicts: {name, url, source_category}
    """
    logger.info("Fetching %s ...", TARGET_URL)
    try:
        response = fetch(TARGET_URL)
    except Exception as e:
        logger.error("Error fetching main page: %s", e)
        return []

    soup = BeautifulSoup(response.content, 'html.parser')
    diseases = []
    seen_urls = set()
    
    # Find the main content area with category headers
    # The structure has headers like "第一類法定傳染病" followed by disease links
    
    # Categories pattern
    category_pattern = re.compile(r'第([一二三四五])類法定傳染病|其他傳染病')
    
    current_category = "其他"
    
    # Process all text nodes and links in order
    content_area = soup.find('div', class_='disease-wrapper') or soup.find('div', id='Content') or soup.body
    
    if not content_area:
        content_area = soup.body
    
    # Iterate through elements in order
    for element in content_area.find_all(['h4', 'a', 'li']):
        text = element.get_text(strip=True)
        
        # Check if this is a category header
        cat_match = category_pattern.search(text)
        if cat_match:
            if cat_match.group(1):
                current_category = f"第{cat_match.group(1)}類"
            else:
                current_category = "其他"
            continue
        
        # Check if this is a disease link
        if element.name == 'a':
            href = element.get('href', '')
            if 'File/Get' in href:
                full_url = urljoin(BASE_URL, href)
                
                if full_url in seen_urls:
                    continue
                
                if not text:
                    continue
                    
                seen_urls.add(full_url)
                diseases.append({
                    'name': text,
                    'url': full_url,
                    'source_category': current_category
                })
            
    return diseases


def get_actual_pdf_url(viewer_url):
    """
    Get the actual document download URL from the viewer page.

    Most links open an HTML viewer that points at the PDF. A few (.docx
    definitions) download the file directly; then the link itself is the URL.
    """
    try:
        res = fetch(viewer_url)
        if sniff_document_kind(res.content):
            return viewer_url
        soup = BeautifulSoup(res.content, 'html.parser')
        pdf_link_tag = soup.select_one('a.viewer-button')
        if not pdf_link_tag:
            embed_tag = soup.select_one('embed')
            if embed_tag:
                pdf_href = embed_tag.get('src')
                if '#' in pdf_href:
                    pdf_href = pdf_href.split('#')[0]
            else:
                logger.warning("No PDF link found in %s", viewer_url)
                return None
        else:
            pdf_href = pdf_link_tag.get('href')
            
        return urljoin(BASE_URL, pdf_href)
    except Exception as e:
        logger.warning("Error finding PDF URL on %s: %s", viewer_url, e)
        return None

def download_and_extract_pdf(full_pdf_url, disease_name, expected_hash=None):
    """
    Download PDF from the actual PDF url, save locally, and extract text content.
    Returns tuple: (text_content, local_pdf_path, pdf_hash)
    If expected_hash is provided and matches, returns (None, local_pdf_path, pdf_hash)
    Returns (None, None, None) on failure.
    """
    try:
        return download_pdf(full_pdf_url, PDF_DIR, disease_name, expected_hash)
    except Exception as e:
        logger.warning("Error processing %s: %s", full_pdf_url, e)
        return None, None, None

