# -*- coding: utf-8 -*-
"""Card/group scoped style helpers.

Only visual primitives shared by several cards are generated here.  A caller
must pass explicit ``uiCard``/``uiGroup`` identifiers, so a future adjustment
can target one card without accidentally changing its siblings.
"""
from __future__ import annotations


def _selector(kind: str, value: str, object_name: str) -> str:
    escaped = str(value).replace('"', '\\"')
    return f'{object_name}[{kind}="{escaped}"]'


def scoped_card_shell(card_ids: tuple[str, ...]) -> str:
    selectors = ",\n".join(_selector("uiCard", card_id, "QGroupBox#panelBox") for card_id in card_ids)
    if not selectors:
        return ""
    return f'''\n{selectors} {{\n    border: 1px solid #BFD2E5;\n    border-radius: 9px;\n    background-color: #FFFFFF;\n}}\n'''


def scoped_group_shell(group_ids: tuple[str, ...]) -> str:
    selectors = ",\n".join(_selector("uiGroup", group_id, "QGroupBox#compactActionGroup") for group_id in group_ids)
    if not selectors:
        return ""
    titles = ",\n".join(
        _selector("uiGroup", group_id, "QGroupBox#compactActionGroup") + "::title" for group_id in group_ids
    )
    return f'''\n{selectors} {{\n    border: 1px solid #D3DFEA;\n    border-radius: 7px;\n    background: #FBFDFF;\n    margin-top: 7px;\n    padding: 5px 4px 4px 4px;\n}}\n{titles} {{\n    color: #36546D;\n    background: #FBFDFF;\n    left: 7px;\n    padding: 0 4px;\n    font-size: 8.8pt;\n    font-weight: 800;\n}}\n'''
