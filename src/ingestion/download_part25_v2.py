#!/usr/bin/env python3
"""
DRS FAA Downloader V2 - OTIMIZADO
Usa lista de seções existentes do arquivo 25_sections.txt
"""
import os

import requests
import base64
import json
import time
import re
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional
import logging

# ========================================
# CONFIGURAÇÃO
# ========================================

BASE_URL = "https://drs.faa.gov"
PART_DESC = "Part 25 - AIRWORTHINESS STANDARDS: TRANSPORT CATEGORY AIRPLANES"
PART_NUMBER = "25"
DOC_TYPE_ID = 8

# Headers (incluir JWT atualizado se necessário)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Referer": "https://drs.faa.gov/browse/FAR/doctypeDetails",
    "Origin": "https://drs.faa.gov",
    "jwt": os.environ.get("DRS_JWT", ""),
    "user": "G"
}

# Diretórios
DATA_DIR = Path("data")
RAW_DIR = DATA_DIR / "part25_raw"
METADATA_DIR = DATA_DIR / "part25_metadata"
LOG_DIR = Path("logs")

# Rate limiting
RATE_LIMIT = 1.0

# ========================================
# SETUP
# ========================================

def setup_directories():
    """Cria estrutura de diretórios"""
    for directory in [DATA_DIR, RAW_DIR, METADATA_DIR, LOG_DIR]:
        directory.mkdir(parents=True, exist_ok=True)

def setup_logging():
    """Configura logging"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / f"download_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_file, encoding='utf-8'),
            logging.StreamHandler()
        ]
    )
    return logging.getLogger(__name__)

# ========================================
# PARSER DO ARQUIVO 25_sections.txt
# ========================================

def parse_sections_file(filepath: str) -> List[str]:
    """
    Parse do arquivo 25_sections.txt para extrair lista de seções
    
    Returns:
        Lista de seções no formato "Sec. 25.X"
    """
    logger = logging.getLogger(__name__)
    sections = []
    
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                
                # Procurar linhas que começam com "Sec. "
                if line.startswith('Sec. '):
                    # Extrair apenas "Sec. 25.XXX" ou "Sec. A25", etc.
                    match = re.match(r'(Sec\. [A-Z]?\d+\.?\d*)', line)
                    if match:
                        section = match.group(1)
                        sections.append(section)
        
        logger.info(f"✓ Encontradas {len(sections)} seções no arquivo")
        return sections
    
    except FileNotFoundError:
        logger.error(f"Arquivo não encontrado: {filepath}")
        raise

# ========================================
# API CALLS
# ========================================

def get_amendment_list(section: str) -> Optional[Dict]:
    """
    Busca lista de emendas para uma seção
    
    Args:
        section: Seção no formato "Sec. 25.21"
    
    Returns:
        JSON com lista de emendas ou None se não existir
    """
    logger = logging.getLogger(__name__)
    
    try:
        url = f"{BASE_URL}/api/browse/documents/amendmentList"
        params = {
            "partNumberDesc": PART_DESC,
            "sectionNumber": section,
            "primaryDocId": "00000000-0000-0000-0000-000000000000",
            "docTypeId": DOC_TYPE_ID
        }
        
        response = requests.get(url, params=params, headers=HEADERS, timeout=30)
        response.raise_for_status()
        
        data = response.json()
        
        # Verificar se tem documentos
        if "docVesrions" in data and len(data["docVesrions"]) > 0:
            return data
        
        logger.warning(f"Seção {section} não possui documentos")
        return None
    
    except requests.exceptions.RequestException as e:
        logger.error(f"Erro ao buscar emendas de {section}: {e}")
        return None

def get_document(uuid: str) -> Optional[Dict]:
    """
    Baixa documento individual
    
    Args:
        uuid: UUID do documento
    
    Returns:
        JSON completo do documento ou None se falhar
    """
    logger = logging.getLogger(__name__)
    
    try:
        url = f"{BASE_URL}/api/browse/documents/summary/{uuid}"
        params = {
            "multiFileFlag": "false",
            "docTypeId": DOC_TYPE_ID
        }
        
        response = requests.get(url, params=params, headers=HEADERS, timeout=30)
        response.raise_for_status()
        
        return response.json()
    
    except requests.exceptions.RequestException as e:
        logger.error(f"Erro ao baixar documento {uuid}: {e}")
        return None

# ========================================
# PROCESSAMENTO
# ========================================

def decode_html(base64_content: str) -> str:
    """Decodifica conteúdo Base64 para HTML"""
    try:
        html_bytes = base64.b64decode(base64_content)
        return html_bytes.decode('utf-8', errors='ignore')
    except Exception as e:
        logging.getLogger(__name__).error(f"Erro ao decodificar Base64: {e}")
        return ""

def sanitize_filename(text: str) -> str:
    """Remove caracteres inválidos de nomes de arquivo"""
    return re.sub(r'[<>:"/\\|?*]', '_', text)

def extract_nprm_links(html_content: str) -> List[str]:
    """
    Extrai links de NPRMs do HTML
    
    Args:
        html_content: HTML decodificado
    
    Returns:
        Lista de identificadores de NPRMs (ex: "64-6", "64-28")
    """
    nprm_links = []
    
    # Procurar padrões de NPRM no HTML
    # Ex: Notice No. 64-6, 64-28, etc.
    patterns = [
        r'Notice No\.\s*(\d+-\d+)',
        r'Notice\s*(\d+-\d+)',
        r'NPRM\s*(\d+-\d+)'
    ]
    
    for pattern in patterns:
        matches = re.findall(pattern, html_content)
        nprm_links.extend(matches)
    
    return list(set(nprm_links))  # Remove duplicatas

def save_document(section: str, doc_data: Dict, html_content: str):
    """
    Salva documento HTML e metadados
    """
    logger = logging.getLogger(__name__)
    
    try:
        # Extrair metadados
        meta = doc_data["metadatas"]
        amendment = meta.get("Amendment", "Unknown")
        effective_date = meta.get("Effective Date", "Unknown")
        status = meta.get("Status", "Unknown")
        
        # Nome do arquivo
        section_clean = section.replace("Sec. ", "").replace(".", "_")
        date_clean = effective_date.replace("/", "-")
        filename_base = f"{section_clean}_{amendment}_{date_clean}_{status}"
        filename_base = sanitize_filename(filename_base)
        
        # Salvar HTML
        html_file = RAW_DIR / f"{filename_base}.html"
        with open(html_file, 'w', encoding='utf-8') as f:
            f.write(html_content)
        
        # Extrair links de NPRMs
        nprm_links = extract_nprm_links(html_content)
        
        # Salvar metadados
        metadata = {
            "uuid": doc_data["id"],
            "section": section,
            "amendment": amendment,
            "effective_date": effective_date,
            "status": status,
            "title": meta.get("Title", ""),
            "cfr_part": meta.get("CFR Part", ""),
            "subpart": meta.get("Subpart/Appendix", ""),
            "nprm_actions": meta.get("NPRM Actions", ""),
            "nprm_links": nprm_links,  # Links extraídos
            "final_rule_actions": meta.get("Final Rule Actions", ""),
            "html_file": str(html_file.name),
            "download_date": datetime.now().isoformat()
        }
        
        metadata_file = METADATA_DIR / f"{filename_base}.json"
        with open(metadata_file, 'w', encoding='utf-8') as f:
            json.dump(metadata, f, indent=2, ensure_ascii=False)
        
        logger.info(f"✓ {section} - {amendment} ({effective_date})")
    
    except Exception as e:
        logger.error(f"Erro ao salvar {section}: {e}")

# ========================================
# MAIN
# ========================================

def download_part25(sections_file: str = "25_sections.txt"):
    """
    Função principal de download usando lista de seções do arquivo
    """
    logger = logging.getLogger(__name__)
    
    logger.info("=" * 60)
    logger.info("DRS FAA DOWNLOADER V2 - OTIMIZADO")
    logger.info("=" * 60)
    
    # Setup
    setup_directories()
    
    # Estatísticas
    stats = {
        "total_sections": 0,
        "total_documents": 0,
        "successful": 0,
        "failed": 0,
        "skipped": 0
    }
    
    start_time = time.time()
    
    try:
        # 1. Carregar lista de seções do arquivo
        logger.info(f"Carregando seções de: {sections_file}")
        sections = parse_sections_file(sections_file)
        stats["total_sections"] = len(sections)
        
        # 2. Para cada seção
        for i, section in enumerate(sections, 1):
            logger.info(f"\n[{i}/{len(sections)}] Processando {section}...")
            
            # Buscar lista de emendas
            amendment_data = get_amendment_list(section)
            
            if not amendment_data:
                stats["skipped"] += 1
                time.sleep(RATE_LIMIT)
                continue
            
            amendments = amendment_data.get("docVesrions", [])
            logger.info(f"  → {len(amendments)} emendas encontradas")
            
            # 3. Para cada emenda
            for amendment in amendments:
                uuid = amendment["id"]
                amendment_name = amendment["metadatas"]["Amendment"]
                
                # Baixar documento
                doc_data = get_document(uuid)
                
                if not doc_data:
                    stats["failed"] += 1
                    time.sleep(RATE_LIMIT)
                    continue
                
                # Decodificar HTML
                html_content = decode_html(doc_data.get("docContent", ""))
                
                if not html_content:
                    logger.warning(f"  ✗ {amendment_name}: conteúdo vazio")
                    stats["failed"] += 1
                    time.sleep(RATE_LIMIT)
                    continue
                
                # Salvar
                save_document(section, doc_data, html_content)
                stats["successful"] += 1
                stats["total_documents"] += 1
                
                # Rate limiting
                time.sleep(RATE_LIMIT)
        
        # 4. Criar índice geral
        create_index(stats)
        
    except KeyboardInterrupt:
        logger.warning("\n⚠ Download interrompido pelo usuário")
    
    except Exception as e:
        logger.error(f"\n❌ Erro fatal: {e}", exc_info=True)
    
    finally:
        # Resumo final
        elapsed = time.time() - start_time
        logger.info("\n" + "=" * 60)
        logger.info("RESUMO DO DOWNLOAD")
        logger.info("=" * 60)
        logger.info(f"Seções processadas: {stats['total_sections']}")
        logger.info(f"Documentos baixados: {stats['successful']}/{stats['total_documents']}")
        logger.info(f"Falhas: {stats['failed']}")
        logger.info(f"Seções sem documentos: {stats['skipped']}")
        logger.info(f"Tempo total: {elapsed/60:.1f} minutos")
        logger.info(f"Dados salvos em: {RAW_DIR.absolute()}")
        logger.info("=" * 60)

def create_index(stats: Dict):
    """Cria arquivo índice geral"""
    logger = logging.getLogger(__name__)
    
    try:
        # Ler todos os metadados
        all_metadata = []
        for meta_file in METADATA_DIR.glob("*.json"):
            with open(meta_file, 'r', encoding='utf-8') as f:
                all_metadata.append(json.load(f))
        
        # Criar índice
        index = {
            "generated_at": datetime.now().isoformat(),
            "part": PART_NUMBER,
            "part_description": PART_DESC,
            "statistics": stats,
            "documents": all_metadata
        }
        
        index_file = DATA_DIR / "part25_index.json"
        with open(index_file, 'w', encoding='utf-8') as f:
            json.dump(index, f, indent=2, ensure_ascii=False)
        
        logger.info(f"\n✓ Índice criado: {index_file}")
    
    except Exception as e:
        logger.error(f"Erro ao criar índice: {e}")

# ========================================
# ENTRY POINT
# ========================================

if __name__ == "__main__":
    import sys
    
    logger = setup_logging()
    
    # Permitir passar arquivo de seções como argumento
    sections_file = sys.argv[1] if len(sys.argv) > 1 else "25_sections.txt"
    
    download_part25(sections_file)
