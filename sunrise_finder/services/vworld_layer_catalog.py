# -*- coding: utf-8 -*-
"""Sunrise Finder VWorld WMS/WFS 2.0 full official layer catalog.

The catalog follows the official VWorld reference's 169 logical service targets.
WMS, WFS and style names are preserved independently, including multi-layer rows.
"""
from __future__ import annotations

from dataclasses import dataclass

from .vworld_layer_catalog_data import (
    OFFICIAL_VWORLD_LAYER_ROWS,
    VWORLD_OFFICIAL_LAYER_COUNT,
    VWORLD_OFFICIAL_REFERENCE_URL,
)

_DEFAULT_CODES: set[str] = set()
_KEYWORDS: dict[str, tuple[str, ...]] = {
    "lt_c_ud801": ("그린벨트", "GB"),
    "lt_c_uq114": ("자연환경", "보전지역"),
    "lt_c_um710": ("상수원보호구역", "수질", "보호구역"),
    "lt_c_um901": ("습지", "생태"),
    "lt_c_uf901": ("백두대간", "산림"),
    "lt_c_uf151": ("산림", "보호"),
    "lt_c_uo101": ("학교", "교육환경", "정온시설"),
    "lt_c_um000": ("축사", "가축", "악취"),
    "lt_c_upisuq158": ("폐기물", "하수", "환경기초"),
    "lt_c_tfismpa": ("해양", "보호구역"),
    "lp_pa_cbnd_bubun": ("지적도", "필지", "토지경계"),
}
_LABEL_FIELDS = {"lt_c_agrixue101": "uname"}


def _split_codes(value: str) -> tuple[str, ...]:
    return tuple(part.strip().lower() for part in str(value or "").split(",") if part.strip())


@dataclass(frozen=True)
class VWorldLayerDefinition:
    code: str
    name: str
    category: str
    default_enabled: bool = False
    analysis_enabled: bool = True
    note: str = ""
    wms_name: str = ""
    wfs_name: str = ""
    style_name: str = ""
    keywords: tuple[str, ...] = ()
    label_field: str = ""
    sld_namespace: str = "sop"

    @property
    def wms_code(self) -> str:
        return self.wms_name.lower()

    @property
    def wfs_code(self) -> str:
        return self.wfs_name.lower()

    @property
    def style_code(self) -> str:
        return self.style_name.lower()

    @property
    def wms_codes(self) -> tuple[str, ...]:
        return _split_codes(self.wms_name)

    @property
    def wfs_codes(self) -> tuple[str, ...]:
        return _split_codes(self.wfs_name)

    @property
    def style_codes(self) -> tuple[str, ...]:
        return _split_codes(self.style_name)

    @property
    def supports_wms(self) -> bool:
        return bool(self.wms_codes)

    @property
    def supports_wfs(self) -> bool:
        return bool(self.wfs_codes)

    @property
    def all_service_codes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((self.code, *self.wms_codes, *self.wfs_codes, *self.style_codes)))

    @property
    def sld_body(self) -> str:
        if not self.label_field or len(self.wms_codes) != 1:
            return ""
        layer_name = f"{self.sld_namespace}:{self.wms_code}" if self.sld_namespace else self.wms_code
        title = self.name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        field = self.label_field.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return (
            '<StyledLayerDescriptor xmlns="http://www.opengis.net/sld" '
            'xmlns:ogc="http://www.opengis.net/ogc" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="1.0.0" '
            'xsi:schemaLocation="http://www.opengis.net/sld StyledLayerDescriptor.xsd">'
            f'<NamedLayer><Name>{layer_name}</Name><UserStyle><Name>Sunrise Finder label</Name>'
            f'<Title>{title}</Title><Abstract>{title}</Abstract><FeatureTypeStyle><Name>name</Name>'
            f'<Rule><Title>{title}</Title><Abstract>{title}</Abstract><TextSymbolizer><Label>'
            f'<ogc:PropertyName>{field}</ogc:PropertyName></Label><Font>'
            '<CssParameter name="font-family">나눔고딕</CssParameter>'
            '<CssParameter name="font-size">10</CssParameter>'
            '<CssParameter name="font-weight">bold</CssParameter></Font><LabelPlacement>'
            '<PointPlacement><AnchorPoint><AnchorPointX>0</AnchorPointX><AnchorPointY>0.5</AnchorPointY>'
            '</AnchorPoint></PointPlacement></LabelPlacement><Fill><CssParameter name="fill">#323232</CssParameter>'
            '</Fill><VendorOption name="maxDisplacement">1</VendorOption></TextSymbolizer></Rule>'
            '</FeatureTypeStyle></UserStyle></NamedLayer></StyledLayerDescriptor>'
        )

    @property
    def search_text(self) -> str:
        return " ".join((self.name, self.category, self.code, self.wms_code, self.wfs_code,
                         self.style_code, self.note, *self.keywords)).casefold()


def _definition(row: tuple[str, str, str, str, str]) -> VWorldLayerDefinition:
    category, name, wms, wfs, style = row
    primary = (_split_codes(wms) or _split_codes(wfs))[0]
    return VWorldLayerDefinition(
        code=primary,
        name=name,
        category=category,
        default_enabled=primary in _DEFAULT_CODES,
        analysis_enabled=bool(_split_codes(wfs)),
        note=f"VWorld 공식 WMS/WFS API 2.0 · {VWORLD_OFFICIAL_REFERENCE_URL}",
        wms_name=wms.lower(),
        wfs_name=wfs.lower(),
        style_name=style.lower(),
        keywords=_KEYWORDS.get(primary, ()),
        label_field=_LABEL_FIELDS.get(primary, ""),
    )


VWORLD_LAYER_CATALOG: tuple[VWorldLayerDefinition, ...] = tuple(
    _definition(row) for row in OFFICIAL_VWORLD_LAYER_ROWS
)
assert len(VWORLD_LAYER_CATALOG) == VWORLD_OFFICIAL_LAYER_COUNT

_CODE_INDEX: dict[str, VWorldLayerDefinition] = {}
for _item in VWORLD_LAYER_CATALOG:
    for _code in _item.all_service_codes:
        _CODE_INDEX.setdefault(_code, _item)


def layer_by_code(code: str) -> VWorldLayerDefinition | None:
    value = str(code or "").strip().lower()
    if value in _CODE_INDEX:
        return _CODE_INDEX[value]
    parts = _split_codes(value)
    return _CODE_INDEX.get(parts[0]) if parts else None



def filter_layer_definitions(
    definitions: tuple[VWorldLayerDefinition, ...] | list[VWorldLayerDefinition] = VWORLD_LAYER_CATALOG,
    *,
    query: str = "",
    category: str = "",
    selected_codes: set[str] | frozenset[str] | tuple[str, ...] = (),
    selected_only: bool = False,
) -> tuple[VWorldLayerDefinition, ...]:
    """Return catalog rows matching the UI search contract without requiring Qt.

    Keeping the predicate in the service layer makes build-time regression tests
    deterministic on Windows and lets the Qt table remain a thin renderer.
    """
    needle = str(query or "").strip().casefold()
    category_value = str(category or "").strip()
    selected = {str(code or "").strip().lower() for code in selected_codes if str(code or "").strip()}
    rows: list[VWorldLayerDefinition] = []
    for definition in definitions:
        matches = not needle or needle in definition.search_text
        matches = matches and (not category_value or definition.category == category_value)
        if selected_only:
            matches = matches and bool(selected.intersection(definition.all_service_codes))
        if matches:
            rows.append(definition)
    return tuple(rows)

def layer_categories() -> tuple[str, ...]:
    return tuple(dict.fromkeys(item.category for item in VWORLD_LAYER_CATALOG))


__all__ = [
    "VWorldLayerDefinition", "VWORLD_LAYER_CATALOG", "VWORLD_OFFICIAL_LAYER_COUNT",
    "VWORLD_OFFICIAL_REFERENCE_URL", "filter_layer_definitions", "layer_by_code", "layer_categories",
]
