"""Descartes FAR deliberados do capturador canônico, por GUID do DRS."""

import re


def normalized_guid(value):
    return re.sub(r'\.\d{4}$', '', str(value or '').strip()).upper()


def excluded_guids(cfg, kind):
    return {normalized_guid(guid) for guid in cfg.get('corpus_exclusions', {}).get(kind, [])}

FAR_DESCARTES_CONHECIDOS = {
    "6EDC677B57E25E12852566730048E773": "Sec. 0.0, emenda 25-85",
    "699EA7811762740D862571A20053B972": "Sec. 0.0, emenda 25-118",
    "DE6DD6802F0727938525671A0043F64D": "25.333 Initial duplicada, 1965-01-02",
}
