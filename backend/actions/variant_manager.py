import re
from typing import Any, Dict, List, Optional, Set
from dataclasses import dataclass, field
from artemis.core.logger import get_logger

logger = get_logger("variant_manager")

class VariantListingState:
    KNOWN_MULTI_VARIANT = "KNOWN_MULTI_VARIANT"
    KNOWN_SINGLE_VALUE = "KNOWN_SINGLE_VALUE"
    UNKNOWN = "UNKNOWN"

@dataclass
class VariantAspect:
    aspect: str
    canonical_aspect: str
    requested: Optional[str] = None
    selected: Optional[str] = None
    available: List[str] = field(default_factory=list)
    required: bool = True
    is_selected: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "aspect": self.aspect,
            "canonical_aspect": self.canonical_aspect,
            "requested": self.requested,
            "selected": self.selected,
            "available": self.available,
            "required": self.required,
            "is_selected": self.is_selected,
            "state": "SELECTED" if self.is_selected else "UNSELECTED"
        }

class VariantManager:
    """
    Universal Category Variant Manager.
    Handles ANY arbitrary product variation (Color, Size, Shoe Size, Storage, RAM,
    Style, Material, Form Factor, Impedance, Voltage, Pack Size, Configuration, etc.).
    Supports dependent multi-step variant selection and live screen reconciliation.
    """

    CANONICAL_SYNONYMS: Dict[str, str] = {
        "us shoe size": "Shoe Size",
        "shoe size": "Shoe Size",
        "shoesize": "Shoe Size",
        "clothing size": "Size",
        "apparel size": "Size",
        "size": "Size",
        "color": "Color",
        "colour": "Color",
        "shade": "Color",
        "storage capacity": "Storage",
        "storage": "Storage",
        "hard drive capacity": "Storage",
        "ssd capacity": "Storage",
        "ram size": "RAM",
        "ram": "RAM",
        "memory": "RAM",
        "form factor": "Form Factor",
        "connectivity": "Connectivity",
        "wireless technology": "Wireless Technology",
        "impedance": "Impedance",
        "material": "Material",
        "voltage": "Voltage",
        "pattern": "Pattern",
        "bundle description": "Bundle",
        "configuration": "Configuration",
        "model": "Model",
        "edition": "Edition",
        "volume": "Volume",
        "fluid ounces": "Volume",
        "fl oz": "Volume",
        "bottle size": "Volume",
        "size type": "Volume",
        "weight": "Weight",
        "net weight": "Weight",
        "item weight": "Weight",
        "pack": "Pack Size",
        "pack size": "Pack Size",
        "count": "Pack Size",
        "quantity": "Pack Size",
        "number in pack": "Pack Size",
        "scent": "Scent",
        "fragrance name": "Scent",
        "flavor": "Flavor",
        "flavour": "Flavor",
    }

    VARIANT_ASPECT_NAMES: Set[str] = {
        "Size", "Shoe Size", "Color", "Storage", "RAM", "Volume",
        "Weight", "Pack Size", "Scent", "Flavor", "Material",
        "Form Factor", "Connectivity", "Wireless Technology",
        "Impedance", "Voltage", "Pattern", "Configuration", "Model", "Edition"
    }

    @classmethod
    def canonicalize_aspect_name(cls, aspect_name: str) -> str:
        clean = re.sub(r"[^\w\s]", " ", aspect_name.lower()).strip()
        clean = re.sub(r"\s+", " ", clean)
        return cls.CANONICAL_SYNONYMS.get(clean, aspect_name.strip().title())

    @classmethod
    def is_image_element(cls, el: Dict[str, Any]) -> bool:
        """Guards against selecting photo gallery image views, thumbnails, or image carousels."""
        cls_name = (el.get("class") or "").lower()
        rid = (el.get("resource-id") or "").lower()
        desc = (el.get("content-desc") or "").lower()
        txt = (el.get("text") or "").lower()

        # Standard interactive UI classes with text are NEVER images
        if any(k in cls_name for k in ["spinner", "button", "radio", "checkbox", "textview"]) and (txt or el.get("clickable")):
            return False

        # 1. Obvious Image Views without selectable text
        if "imageview" in cls_name and not txt:
            return True

        # 2. Resource IDs pointing to image galleries or thumbnails
        if any(k in rid for k in ["image_gallery", "gallery_image", "item_image", "photo_pager", "image_zoom", "thumbnail"]):
            return True

        # 3. Content description indicating photo index
        if re.search(r"\b(?:photo|picture|thumbnail|slide)\b", desc) and not any(k in desc for k in ["select", "choose", "option"]):
            return True

        return False

    _is_image_element = is_image_element

    @classmethod
    def determine_listing_variant_state(
        cls,
        item_details: Optional[Dict[str, Any]],
        screen_variant_controls: Optional[Dict[str, Any]]
    ) -> str:
        """Categorizes whether the listing is KNOWN_MULTI_VARIANT, KNOWN_SINGLE_VALUE, or UNKNOWN."""
        if item_details:
            group = item_details.get("primaryItemGroup") or item_details.get("itemGroup")
            if (group and group.get("varyingAspects")) or item_details.get("varyingAspects"):
                return VariantListingState.KNOWN_MULTI_VARIANT

        if screen_variant_controls:
            if screen_variant_controls.get("has_variants") or screen_variant_controls.get("variant_controls"):
                return VariantListingState.KNOWN_MULTI_VARIANT

        if item_details and "estimatedAvailabilities" in item_details:
            # If item details are fully loaded and have no varyingAspects
            return VariantListingState.KNOWN_SINGLE_VALUE

        return VariantListingState.UNKNOWN

    @classmethod
    def merge_api_and_screen(
        cls,
        item_details: Optional[Dict[str, Any]],
        screen_variant_controls: Optional[Dict[str, Any]]
    ) -> Dict[str, VariantAspect]:
        """
        Merges Browse API varyingAspects schema with live mobile screen selected states.
        Source of Truth:
        - API provides total available variation options for the item group.
        - Screen provides currently selected or enabled UI controls on the user's phone.
        """
        aspects_map: Dict[str, VariantAspect] = {}

        # 1. Ingest API varying aspects
        if item_details:
            group = item_details.get("primaryItemGroup") or item_details.get("itemGroup") or {}
            varying = group.get("varyingAspects") or item_details.get("varyingAspects") or []
            for v in varying:
                name = v.get("name") or "Option"
                canon = cls.canonicalize_aspect_name(name)
                values = v.get("values")
                if not values and "aspectValues" in v:
                    values = [av.get("value") for av in v.get("aspectValues", []) if isinstance(av, dict) and av.get("value")]
                values = values or []
                aspects_map[canon] = VariantAspect(
                    aspect=name,
                    canonical_aspect=canon,
                    available=values,
                    required=True,
                    is_selected=False
                )

        # 2. Ingest & Overlay Live Screen Controls
        if screen_variant_controls:
            ctrls = screen_variant_controls.get("variant_controls") or []
            for c in ctrls:
                c_name = c.get("name") or "Option"
                canon = cls.canonicalize_aspect_name(c_name)
                curr_val = c.get("current_value")
                is_sel = bool(c.get("is_selected", False))

                if canon in aspects_map:
                    if curr_val and curr_val.lower() not in {"select", "choose", "please select", "none"}:
                        aspects_map[canon].selected = curr_val
                        aspects_map[canon].is_selected = True
                else:
                    aspects_map[canon] = VariantAspect(
                        aspect=c_name,
                        canonical_aspect=canon,
                        selected=curr_val if is_sel else None,
                        available=[curr_val] if curr_val else [],
                        required=True,
                        is_selected=is_sel
                    )

        return aspects_map

    @classmethod
    def validate_requested_variants(
        cls,
        requested_variants: Dict[str, str],
        aspects_map: Dict[str, VariantAspect]
    ) -> Dict[str, Any]:
        """
        Validates user-requested variants against available options.
        If an option is unavailable, suggests near alternatives rather than failing silently.
        """
        matched: Dict[str, str] = {}
        unavailable: Dict[str, Dict[str, Any]] = {}

        for req_aspect, req_val in requested_variants.items():
            canon_aspect = cls.canonicalize_aspect_name(req_aspect)
            aspect_obj = aspects_map.get(canon_aspect)

            if not aspect_obj:
                # Aspect not constrained in this listing
                matched[req_aspect] = req_val
                continue

            # Check if requested value is in available options
            val_norm = req_val.strip().lower()
            avail_norm_map = {str(opt).strip().lower(): str(opt) for opt in aspect_obj.available}

            if val_norm in avail_norm_map:
                matched[canon_aspect] = avail_norm_map[val_norm]
            else:
                # Substring or fuzzy match
                found_fuzzy = None
                for a_low, a_orig in avail_norm_map.items():
                    if val_norm in a_low or a_low in val_norm:
                        found_fuzzy = a_orig
                        break
                if found_fuzzy:
                    matched[canon_aspect] = found_fuzzy
                else:
                    unavailable[canon_aspect] = {
                        "requested": req_val,
                        "available_alternatives": aspect_obj.available[:5]
                    }

        is_valid = len(unavailable) == 0
        return {
            "is_valid": is_valid,
            "matched_variants": matched,
            "unavailable_variants": unavailable,
        }
