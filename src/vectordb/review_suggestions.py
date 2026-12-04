"""Lê sugestões nas planilhas históricas sem editar arquivos ou aplicar decisões."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile


NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def read_suggestions(directory):
    if directory is None or not directory.exists():
        return {}
    result = {}
    for path in sorted(directory.glob('revisao_herda*.xlsx')):
        with ZipFile(path) as archive:
            shared = []
            if 'xl/sharedStrings.xml' in archive.namelist():
                shared = [''.join(t.text or '' for t in node.findall('.//m:t', NS)) for node in
                          ET.fromstring(archive.read('xl/sharedStrings.xml')).findall('m:si', NS)]
            sheets = ET.fromstring(archive.read('xl/workbook.xml')).findall('m:sheets/m:sheet', NS)
            relationships = ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
            targets = {r.get('Id'): r.get('Target') for r in relationships}
            for sheet in sheets:
                target = targets[sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
                filename = target.lstrip('/') if target.startswith('/') else 'xl/' + target
                rows = ET.fromstring(archive.read(filename)).findall('m:sheetData/m:row', NS)
                is_v2 = path.stem != 'revisao_herda_de'
                for row in rows:
                    cells = {}
                    for cell in row.findall('m:c', NS):
                        value = cell.find('m:v', NS)
                        value = value.text or '' if value is not None else ''
                        if cell.get('t') == 's':
                            value = shared[int(value)] if value else ''
                        elif cell.get('t') == 'inlineStr':
                            value = ''.join(t.text or '' for t in cell.findall('.//m:t', NS))
                        cells[re.sub(r'\d+', '', cell.get('r'))] = value
                    section = cells.get('C', '').strip()
                    suggestion = cells.get('G' if is_v2 else 'F', '').strip()
                    decision = cells.get('J' if is_v2 else 'I', '').strip()
                    if (not re.fullmatch(r'4b\.\d+(?:-\d+)?', section)
                            or not re.fullmatch(r'25\.\d+', suggestion) or decision):
                        continue
                    number = row.get('r')
                    end = 'I' if is_v2 and sheet.get('name') == 'Confiantes' else 'K' if is_v2 else 'J'
                    source = f"{path.name} {sheet.get('name')}!C{number}:{end}{number} ({cells.get('B', '')})"
                    result.setdefault(section, []).append({'section': suggestion, 'source': source})
    return result
