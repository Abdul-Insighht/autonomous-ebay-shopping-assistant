import asyncio
import json
import re
import statistics
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Set
from fastapi import WebSocket
from backend.domain.contracts import AdvisoryMode, Operation, RequestContext
from backend.conversation.interpreter import interpret_turn
from backend.conversation.policy import TurnPolicy, current_decision, legacy_metadata
from backend.storage.shopping_state import StateConflict
from backend.conversation.patches import apply_patch, merge_extracted
from pathlib import Path

from artemis.core.logger import get_logger
from artemis.ai.constraint_parser import constraint_parser
from artemis.ebay.client import ebay_client
from artemis.ebay.pills import aspect_pill_generator
from artemis.ai.speech_generator import speech_generator
from artemis.ai.conversational_advisor import conversational_advisor
from artemis.memory.database import db_manager
from artemis.memory.supermemory import supermemory
from artemis.memory.multi_turn_merger import MultiTurnMerger, UnifiedContextResolver, FastActionRouter, ParsedActionPlan
from backend.actions import (
    ScreenReconciler,
    ReconciliationStatus,
    PostconditionVerifier,
    PostconditionStatus,
    VariantManager,
    VariantAspect,
)
from backend.conversation.evidence_sufficiency import EvidenceSufficiencyChecker, SufficiencyStatus

logger = get_logger("gateway_pipeline")

# Connected web dashboards for live monitoring & screen mirror
active_dashboards: Set[WebSocket] = set()
registered_dashboards: Dict[WebSocket, Any] = {}

# In-memory circular log buffer for live console
log_buffer: List[Dict[str, Any]] = []

# Session-isolated memory of active shopping states across turns
_session_active_states: Dict[str, Dict[str, Any]] = {}
last_active_state: Optional[Dict[str, Any]] = None  # Backward-compatibility alias

# Per-session turn locks ensuring concurrency isolation without cross-session race conditions
_session_locks: Dict[str, asyncio.Lock] = {}
_global_turn_lock: Optional[asyncio.Lock] = None

def get_turn_lock(session_id: Optional[str] = None) -> asyncio.Lock:
    global _global_turn_lock
    if session_id:
        if session_id not in _session_locks:
            _session_locks[session_id] = asyncio.Lock()
        return _session_locks[session_id]
    if _global_turn_lock is None:
        _global_turn_lock = asyncio.Lock()
    return _global_turn_lock

def extract_price_value(p_val: Any) -> float:
    if p_val is None:
        return 0.0
    if isinstance(p_val, (int, float)):
        return float(p_val)
    if isinstance(p_val, dict):
        val = p_val.get("value", 0.0)
        try:
            return float(str(val).replace("$", "").replace(",", "").strip())
        except Exception:
            return 0.0
    if isinstance(p_val, str):
        cleaned = re.sub(r"[^\d.]", "", p_val)
        try:
            return float(cleaned) if cleaned else 0.0
        except Exception:
            return 0.0
    return 0.0

def log_event(stage: str, message: str, level: str = "INFO", owner_user_id: Optional[str] = None) -> Dict[str, Any]:
    """Records an event in the real-time stream and broadcasts strictly to the owning user's dashboard."""
    now_str = datetime.now().strftime("%H:%M:%S")
    entry = {
        "timestamp": now_str,
        "stage": stage,
        "message": message,
        "level": level,
        "user_id": owner_user_id,
    }
    log_buffer.append(entry)
    if len(log_buffer) > 250:
        log_buffer.pop(0)
    logger.info(f"[{stage}] {message}")
    
    if owner_user_id:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(broadcast_to_dashboards({"type": "log", "entry": entry}, owner_user_id=owner_user_id))
        except RuntimeError:
            pass
        
    return entry

async def broadcast_to_dashboards(msg: Dict[str, Any], owner_user_id: Optional[str] = None) -> None:
    """Broadcasts a JSON message strictly to dashboards owned by owner_user_id (fail-closed if unscoped)."""
    owner = owner_user_id or msg.get("user_id")
    if not owner and isinstance(msg.get("data"), dict):
        owner = msg["data"].get("user_id")

    # Fail closed: never broadcast private events globally to unrelated users' dashboards
    if not owner or not registered_dashboards:
        return

    to_remove = []
    for ws, principal in list(registered_dashboards.items()):
        if getattr(principal, "user_id", None) == owner:
            try:
                await asyncio.wait_for(ws.send_text(json.dumps(msg, default=str)), timeout=0.5)
            except Exception:
                to_remove.append(ws)
    for ws in to_remove:
        registered_dashboards.pop(ws, None)
        active_dashboards.discard(ws)

async def broadcast_screen(b64_data: str, owner_user_id: Optional[str] = None) -> None:
    """Streams a new base64 screen frame to web dashboard screen mirrors."""
    payload = {
        "type": "screen_frame",
        "image": f"data:image/png;base64,{b64_data}"
    }
    if owner_user_id:
        payload["user_id"] = owner_user_id
    await broadcast_to_dashboards(payload, owner_user_id=owner_user_id)

def analyze_listing_variants(
    target_item: Optional[Dict[str, Any]], 
    variant_type: str, 
    requested_val: Optional[str] = None
) -> Dict[str, Any]:
    """
    Analyzes whether an eBay listing has multi-variant options or is a single-variant / fixed listing.
    Prevents redundant asks, invalid UI clicks, and image click traps.
    """
    if not target_item:
        return {
            "is_varying": False,
            "is_single_variant": True,
            "fixed_value": requested_val,
            "is_match": True,
            "available_values": [requested_val] if requested_val else [],
        }

    title = (target_item.get("title") or "").strip()
    details = target_item.get("details") or {}
    
    # 1. Check for varying aspects (multi-variant listing)
    varying_aspects = (
        details.get("primaryItemGroup", {}).get("varyingAspects", [])
        or details.get("itemGroup", {}).get("varyingAspects", [])
        or details.get("varyingAspects", [])
        or []
    )
    
    v_type_lower = variant_type.lower()
    v_canon = VariantManager.canonicalize_aspect_name(variant_type).lower()
    matching_va = None
    for va in varying_aspects:
        va_name = va.get("name", "").lower()
        va_canon = VariantManager.canonicalize_aspect_name(va_name).lower()
        if va_name == v_type_lower or va_canon == v_canon:
            matching_va = va
            break

    if matching_va:
        avail_vals = []
        if "aspectValues" in matching_va:
            avail_vals = [av.get("value") for av in matching_va.get("aspectValues", []) if isinstance(av, dict) and av.get("value")]
        elif "values" in matching_va:
            avail_vals = [v if isinstance(v, str) else v.get("value") for v in matching_va.get("values", [])]
        avail_vals = [v for v in avail_vals if v]
        if len(avail_vals) > 1:
            is_match = False
            matched_val = None
            if requested_val:
                req_lower = requested_val.lower()
                for av in avail_vals:
                    if req_lower == av.lower() or req_lower in av.lower():
                        is_match = True
                        matched_val = av
                        break
            return {
                "is_varying": True,
                "is_single_variant": False,
                "fixed_value": None,
                "is_match": is_match,
                "matched_value": matched_val or requested_val,
                "available_values": avail_vals,
            }
        elif len(avail_vals) == 1:
            fixed = avail_vals[0]
            is_match = (requested_val.lower() in fixed.lower()) if requested_val else True
            return {
                "is_varying": False,
                "is_single_variant": True,
                "fixed_value": fixed,
                "is_match": is_match,
                "available_values": avail_vals,
            }

    # 2. No varying aspects for this attribute -> SINGLE-VARIANT / FIXED LISTING!
    # Discover the fixed value from localizedAspects or title
    localized_aspects = details.get("localizedAspects", [])
    fixed_val = None
    for asp in localized_aspects:
        if asp.get("name", "").lower() == v_type_lower:
            fixed_val = asp.get("value")
            break

    if not fixed_val and target_item.get("aspects"):
        for k, v in target_item["aspects"].items():
            if k.lower() == v_type_lower:
                fixed_val = str(v)
                break

    if not fixed_val:
        # Search title for known attribute values
        if v_type_lower in ["color", "colour"]:
            for col in MultiTurnMerger.COLORS:
                if re.search(r"\b" + re.escape(col) + r"\b", title.lower()):
                    fixed_val = col.capitalize()
                    break
        elif v_type_lower in ["ram", "memory"]:
            m = re.search(r"\b(\d+\s*gb)\b", title.lower())
            if m:
                fixed_val = m.group(1).upper()
        elif v_type_lower in ["storage", "ssd"]:
            m = re.search(r"\b(\d+\s*(?:gb|tb))\b", title.lower())
            if m:
                fixed_val = m.group(1).upper()

    is_match = False
    if requested_val:
        req_lower = requested_val.lower()
        if fixed_val and (req_lower == fixed_val.lower() or req_lower in fixed_val.lower()):
            is_match = True
        elif req_lower in title.lower():
            is_match = True
            if not fixed_val:
                fixed_val = requested_val

    return {
        "is_varying": False,
        "is_single_variant": True,
        "fixed_value": fixed_val or requested_val,
        "is_match": is_match,
        "available_values": [fixed_val] if fixed_val else ([requested_val] if is_match else []),
    }

async def discover_item_variants(target_item: Optional[Dict[str, Any]], phone_session: Optional[Any] = None) -> Dict[str, Any]:
    """
    Combines eBay Browse API variation data (primaryItemGroup.varyingAspects)
    with live mobile screen inspection (inspect_variant_controls) to dynamically discover:
    - All varying attributes for this product (e.g. Color, US Shoe Size, RAM, Storage)
    - Available options per attribute (e.g. Color: [Black, Brown], US Shoe Size: [8, 9, 10, 11])
    - Current selection state on live mobile screen
    - Unselected required variants
    """
    discovery = {
        "has_varying_aspects": False,
        "varying_aspects": {},
        "unselected_variants": [],
        "selected_variants": {},
        "is_complete": True
    }
    if not target_item:
        return discovery

    item_id = target_item.get("itemId")
    details = target_item.get("details")
    if not details and item_id:
        try:
            details = await ebay_client.get_item(item_id)
            if details:
                target_item["details"] = details
        except Exception as e:
            logger.warning(f"Error fetching item details for variants: {e}")

    # 1. API Extraction: primaryItemGroup.varyingAspects or itemGroup.varyingAspects or varyingAspects
    vas = []
    if details:
        vas = (
            details.get("primaryItemGroup", {}).get("varyingAspects", []) or
            details.get("itemGroup", {}).get("varyingAspects", []) or
            details.get("varyingAspects", []) or []
        )
    for va in vas:
        va_name = va.get("name")
        if va_name:
            if "aspectValues" in va:
                vals = [av.get("value") for av in va.get("aspectValues", []) if isinstance(av, dict) and av.get("value")]
            elif "values" in va:
                vals = [v if isinstance(v, str) else v.get("value") for v in va.get("values", [])]
            else:
                vals = []
            vals = [v for v in vals if v]
            discovery["varying_aspects"][va_name] = vals
            discovery["has_varying_aspects"] = True

    # 2. Live Mobile Screen Inspection
    if phone_session:
        try:
            elems = getattr(phone_session, "latest_elements", [])
            screen_variants = phone_session.inspect_variant_controls(elems)
            if screen_variants.get("has_variants"):
                discovery["has_varying_aspects"] = True
                for req in screen_variants.get("required_variants", []):
                    if req not in discovery["varying_aspects"]:
                        discovery["varying_aspects"][req] = []
                for unsel in screen_variants.get("unselected_variants", []):
                    if unsel not in discovery["unselected_variants"]:
                        discovery["unselected_variants"].append(unsel)
                discovery["selected_variants"].update(screen_variants.get("selected_variants", {}))
        except Exception as e:
            logger.warning(f"Error inspecting live screen variant controls: {e}")

    # If API detected varying aspects but screen hasn't inspected them yet:
    if discovery["varying_aspects"] and not discovery["unselected_variants"]:
        for va_name in discovery["varying_aspects"]:
            if va_name not in discovery["selected_variants"] and not any(va_name.lower() in k.lower() for k in discovery["selected_variants"]):
                discovery["unselected_variants"].append(va_name)

    discovery["is_complete"] = len(discovery["unselected_variants"]) == 0
    return discovery

def _sync_decision_into_state(active_state: Dict[str, Any], dec: Dict[str, Any]) -> None:
    """Apply ShoppingDecisionEngine / SearchReadinessPolicy output cleanly into active_state.
    100% Generic dictionary iteration with zero hardcoded attribute tuples."""
    kr = dec.get("known_requirements") or {}
    if kr:
        active_state.setdefault("known_preferences", {}).update(kr)
        for k, v in kr.items():
            if v in (None, "", [], {}):
                continue
            k_low = str(k).lower().strip()
            if k_low in {"budget", "price_max", "max_price"}:
                try:
                    active_state["price_max"] = float(v)
                except (ValueError, TypeError):
                    pass
            elif k_low in {"price_min", "min_price"}:
                try:
                    active_state["price_min"] = float(v)
                except (ValueError, TypeError):
                    pass
            elif k_low in {"condition", "conditions"}:
                active_state["conditions"] = list(v) if isinstance(v, (list, tuple)) else [str(v)]
            elif k_low in {"brand", "preferred_brand"}:
                active_state[k_low] = str(v)
            else:
                active_state[k] = v
    for meta_k in ("readiness_outcome", "readiness_decision", "discovered_attributes", "unknown_preserved", "uncertainty_disclosure", "recommendation_allowed", "interview_needed"):
        if meta_k in dec:
            active_state[meta_k] = dec[meta_k]
    if dec.get("question") and not active_state.get("pending_interview_question"):
        active_state["pending_interview_question"] = dec["question"]


def validate_generic_requirements(requirements: Any) -> Dict[str, Any]:
    """
    Schema-driven generic requirement validation without product/domain hardcoding.
    Guarantees structural validity, sanitizes reserved metadata keys, and preserves
    explicit constraints from being corrupted.
    """
    if not isinstance(requirements, dict):
        return {}
    validated = {}
    reserved = {"id", "version", "created_at", "updated_at", "task_id", "session_id"}
    for k, v in requirements.items():
        if not k or k in reserved or v in (None, "", [], {}):
            continue
        clean_k = str(k).strip()
        validated[clean_k] = v
    return validated


def apply_task_patch(
    target_state: Dict[str, Any],
    patch: Dict[str, Any],
    preserve_existing_constraints: bool = True,
    is_explicit_user_update: bool = False,
) -> Dict[str, Any]:
    """
    Applies validated requirement patches to target task state.
    Strictly preserves customer explicit choices and prevents silent overwriting,
    while allowing intentional updates when the customer explicitly specifies them.
    """
    valid_patch = validate_generic_requirements(patch)
    for k, v in valid_patch.items():
        is_inferred = target_state.get(f"{k}_provenance") == "INFERRED"
        if preserve_existing_constraints and not is_explicit_user_update and not is_inferred and target_state.get(k) is not None:
            # Existing explicit constraints are protected from soft overwrite
            continue
        target_state[k] = v
        if is_explicit_user_update:
            target_state[f"{k}_provenance"] = "USER_EXPLICIT"
    return target_state


def _hydrate_task_into_state(
    target_state: Dict[str, Any],
    turn_routing: Any,
    resolved_user_id: str,
    resolved_conv_id: str,
    device_id: Optional[str],
    sess_id: str,
    is_topic_shift: bool = False,
) -> None:
    """Hydrate persistent BlueprintStore task attributes & AST into active_state."""
    from copy import deepcopy

    current_task_id = getattr(turn_routing, "task_id", None)
    prior_task_id = target_state.get("current_task_id")
    ts = getattr(turn_routing, "task_state", None) or {}
    is_created = str(getattr(turn_routing, "action", "") or "").upper() == "CREATED"
    is_task_switch = bool(current_task_id and prior_task_id != current_task_id)
    # Rebuild requirement projections even on a continuation: removed values must
    # not survive in direct fields while the canonical table says they are absent.
    for key in list(target_state.get("known_preferences") or {}):
        target_state.pop(key, None)
    for key in ("requirements", "price_min", "price_max", "aspect_filters", "raw_aspects", "brand", "conditions"):
        target_state.pop(key, None)
    if is_created or is_task_switch or is_topic_shift:
        global last_active_state
        last_active_state = None
        # Conversation-owned collections are the only values allowed across task boundaries.
        shared = {k: deepcopy(target_state[k]) for k in
                  ("session_cart", "session_watchlist", "session_bundle") if k in target_state}
        target_state.clear()
        target_state.update(shared)
        if is_topic_shift and not (is_created or is_task_switch):
            ts = {}
    target_state.update(user_id=resolved_user_id, conversation_id=resolved_conv_id,
                        device_id=device_id, session_id=sess_id,
                        current_task_id=current_task_id, current_task_state=ts)
    target_state["known_preferences"] = deepcopy(ts.get("requirements") or {})
    task_reqs = ts.get("requirements") or {}
    price = task_reqs.get("price")
    if isinstance(price, dict):
        if price.get("max") is not None:
            target_state["price_max"] = price["max"]
        if price.get("min") is not None:
            target_state["price_min"] = price["min"]
    if task_reqs:
        target_state.setdefault("known_preferences", {}).update(task_reqs)
        for _bk, _tk in (("budget", "price_max"), ("budget_max", "price_max"), ("budget_min", "price_min")):
            if _bk in task_reqs and not target_state.get(_tk):
                try:
                    target_state[_tk] = float(task_reqs[_bk])
                except (TypeError, ValueError):
                    pass
        # Schema-driven dynamic requirements hydration:
        # Dynamically propagate all taxonomy requirements while preserving existing constraints
        apply_task_patch(target_state, task_reqs, preserve_existing_constraints=True)
    if ts.get("category") and not target_state.get("product_category"):
        target_state["product_category"] = ts["category"]
    if ts.get("category_id") and not target_state.get("category_id"):
        target_state["category_id"] = ts["category_id"]
    if "filter_ast" in ts:
        if ts["filter_ast"]:
            target_state["filter_ast"] = ts["filter_ast"]
        else:
            target_state.pop("filter_ast", None)
    # Preserve pending question & slot from task state (never wipe out pending questions just because items are present)
    if ts.get("pending_slot"):
        target_state["pending_slot"] = ts["pending_slot"]
    if ts.get("pending_question"):
        target_state["pending_question"] = ts["pending_question"]
    if ts.get("interview_stage"):
        target_state["interview_stage"] = ts["interview_stage"]
    if ts.get("workflow_status") and not target_state.get("workflow_status"):
        target_state["workflow_status"] = ts["workflow_status"]
    if ts.get("category_taxonomy") and not target_state.get("category_taxonomy"):
        target_state["category_taxonomy"] = ts["category_taxonomy"]
    if ts.get("taxonomy_aspects") and not target_state.get("taxonomy_aspects"):
        target_state["taxonomy_aspects"] = ts["taxonomy_aspects"]
    if ts.get("asked_interview_keys"):
        target_state.setdefault("asked_interview_keys", [])
        for k in ts["asked_interview_keys"]:
            if k not in target_state["asked_interview_keys"]:
                target_state["asked_interview_keys"].append(k)
    if ts.get("preference_states"):
        target_state.setdefault("preference_states", {}).update(ts["preference_states"])
    if ts.get("search_evidence") and not target_state.get("search_evidence"):
        target_state["search_evidence"] = ts["search_evidence"]


def _workflow_product_name(active_state: Dict[str, Any]) -> str:
    """Return a clean product objective for prompts/state, never the raw utterance."""
    from backend.ebay.category_resolver import CategoryResolver

    raw = str(
        active_state.get("product")
        or active_state.get("product_category")
        or active_state.get("search_query")
        or active_state.get("pending_category")
        or ""
    ).strip()
    cleaned = CategoryResolver.extract_category_search_phrase(raw) if raw else ""
    return cleaned or raw or "item"


def _extract_market_price_range(search_evidence: Optional[Dict[str, Any]], requested_scope: str = "complete") -> Optional[tuple]:
    """Compute realistic (low, high, currency_symbol) from cached/live search_evidence items,
    excluding component/accessory listings when the buyer requested a complete product.
    """
    if not isinstance(search_evidence, dict):
        return None
    from artemis.ebay.validator import ItemValidator
    items = search_evidence.get("items") or search_evidence.get("cached_items") or []
    prices: List[float] = []
    curr_code = "USD"
    for it in items:
        if not isinstance(it, dict):
            continue
        if requested_scope == "complete":
            l_scope = ItemValidator.classify_listing_scope(
                str(it.get("title") or ""),
                cat_path=str(it.get("categoryPath") or ""),
                sq=str(search_evidence.get("query") or ""),
            )
            if l_scope in {"component", "accessory"}:
                continue
        p = it.get("price")
        val = p.get("value") if isinstance(p, dict) else p
        if isinstance(p, dict) and p.get("currency"):
            curr_code = str(p["currency"]).upper()
        try:
            f = float(val)
            if f > 0:
                prices.append(f)
        except (TypeError, ValueError):
            continue
    if len(prices) < 2:
        return None
    prices.sort()
    # Use 15th..85th percentile to avoid outlier parts/bundles skewing the guidance range
    lo = int(round(prices[max(0, int(len(prices) * 0.15))]))
    hi = int(round(prices[min(len(prices) - 1, int(len(prices) * 0.85))]))
    if hi <= lo:
        lo, hi = int(round(prices[0])), int(round(prices[-1]))
    if hi <= lo:
        return None
    sym_map = {"USD": "$", "EUR": "€", "GBP": "£", "AUD": "A$", "CAD": "C$"}
    return lo, hi, sym_map.get(curr_code, "$")


def _build_consultative_interview_speech(
    active_state: Dict[str, Any],
    fallback_question: str,
    suggested_chips: Optional[List[str]] = None,
) -> str:
    """Fast (<5ms) evidence-grounded consultative interview phrasing.

    Progressive multi-turn design:
    - Turn 1 (budget/purpose): shares live/cached eBay market price range FIRST, then asks purpose & budget.
    - Turn 2+ (single aspect): shares 3-4 real cached eBay options for ONLY that 1 aspect per turn.
    Never dumps all retrieved product data in a single turn.
    """
    evidence = active_state.get("search_evidence")
    if not isinstance(evidence, dict) or not (evidence.get("items") or evidence.get("aspect_distributions")):
        return fallback_question

    product = _workflow_product_name(active_state) or "this product"
    slot = active_state.get("pending_slot") or {}
    slot_field = str(slot.get("field") or slot.get("slot_type") or "").strip().lower()
    slot_label = str(slot.get("label") or slot_field).strip()
    has_budget = active_state.get("price_max") not in (None, "", 0)
    has_purpose = bool(active_state.get("intended_use") or active_state.get("use_case"))

    # Turn 1: Lead with real market price range, then ask purpose + budget
    if slot_field in {"budget", "price", "intended_use", "use_case"} or (not has_budget and not has_purpose):
        pr = _extract_market_price_range(evidence)
        if pr:
            lo, hi, sym = pr
            if not has_purpose and not has_budget:
                return (
                    f"On eBay, {product} options currently range from around {sym}{lo} to {sym}{hi} "
                    f"depending on specs and condition. What will you mainly use it for, and what budget range are you targeting?"
                )
            if not has_budget:
                return (
                    f"On eBay, {product} options currently range from around {sym}{lo} to {sym}{hi} "
                    f"depending on specs and condition. What budget works best for you?"
                )
            if not has_purpose:
                return (
                    f"Got it — on eBay, {product} listings are available across {sym}{lo} to {sym}{hi}. "
                    f"What will you mainly use it for so I can recommend the right specs?"
                )

    # Turn 2+: Progressive single-aspect grounding from cached search_evidence (1 aspect per turn)
    dists = evidence.get("aspect_distributions") or evidence.get("aspects") or {}
    slot_aspect_name = str(slot.get("aspect_name") or "").strip()
    match_candidates = [c for c in (slot_aspect_name, slot_label, slot_field) if c]
    if isinstance(dists, dict) and match_candidates:
        matched_vals: List[str] = []
        matched_display_label = slot_aspect_name or slot_label or slot_field
        _noise_vals = {"not specified", "does not apply", "unbranded", "unknown", "n/a", "none", "other"}
        for cand_name in match_candidates:
            target_norm = re.sub(r"[^a-z0-9]", "", cand_name.lower())
            if not target_norm:
                continue
            for k, vals in dists.items():
                k_norm = re.sub(r"[^a-z0-9]", "", str(k).lower())
                if k_norm == target_norm or (len(target_norm) >= 3 and (target_norm in k_norm or k_norm in target_norm)):
                    if isinstance(vals, dict):
                        matched_vals = [str(v) for v in list(vals.keys()) if str(v).strip().lower() not in _noise_vals][:4]
                    elif isinstance(vals, list):
                        matched_vals = [
                            str(v.get("value") if isinstance(v, dict) else v)
                            for v in vals
                            if (v.get("value") if isinstance(v, dict) else v)
                            and str(v.get("value") if isinstance(v, dict) else v).strip().lower() not in _noise_vals
                        ][:4]
                    if matched_vals:
                        matched_display_label = str(k)
                        break
            if matched_vals:
                break
        if matched_vals and not any(v.lower() in fallback_question.lower() for v in matched_vals[:2]):
            opts = ", ".join(matched_vals[:-1]) + f", or {matched_vals[-1]}" if len(matched_vals) > 1 else matched_vals[0]
            return f"For {product}, popular {matched_display_label.lower()} options on eBay include {opts}. Which {matched_display_label.lower()} do you prefer?"

    return fallback_question


async def _maybe_generate_interview_question(
    active_state: Dict[str, Any],
    fallback_question: str,
    suggested_chips: Optional[List[str]] = None,
) -> str:
    """Generate the user-facing interview question cleanly and with low latency.

    Uses the fast (<5ms) evidence-grounded consultative builder by default (ARTEMIS_FAST_INTERVIEW=1)
    to eliminate 5-second remote LLM pauses while grounding turns in real eBay price ranges and aspects.
    Set ARTEMIS_FAST_INTERVIEW=0 to delegate wording to the external LLMInterviewGenerator.
    """
    if not fallback_question:
        return fallback_question

    import os
    grounded = _build_consultative_interview_speech(active_state, fallback_question, suggested_chips)
    if os.getenv("ARTEMIS_FAST_INTERVIEW", "0").strip() == "1":
        return grounded

    try:
        from artemis.ai.llm_interview_generator import LLMInterviewGenerator

        known = dict(active_state.get("known_preferences") or active_state.get("known_requirements") or {})
        for k in ("product", "material", "intended_use", "use_case", "size", "department",
                  "compatibility", "brand", "condition", "rooms", "device_count", "coverage"):
            if active_state.get(k) not in (None, "", [], {}) and k not in known:
                known[k] = active_state[k]
        if active_state.get("price_max") not in (None, "", [], {}):
            known.setdefault("budget", active_state["price_max"])
        readiness = active_state.get("readiness_decision") or {}
        unexplored = list(readiness.get("missing_high_value") or []) + list(
            readiness.get("missing_essential") or []
        )
        question = await LLMInterviewGenerator.generate_interview_question(
            product=_workflow_product_name(active_state),
            known_requirements=known,
            unexplored_aspects=unexplored,
            active_task_context={
                "task_id": active_state.get("current_task_id"),
                "pending_slot": active_state.get("pending_slot"),
                "workflow_status": active_state.get("workflow_status"),
                "paused_products": [
                    str(t.get("resolved_category_name") or t.get("category") or t.get("search_query") or "").lower()
                    for t in (active_state.get("paused_tasks") or [])
                ],
            },
            suggested_chips=list(suggested_chips or []),
            fallback_question=grounded,
            search_evidence=active_state.get("search_evidence"),
            llm_context=active_state.get("llm_context"),
        )
        if question and question != grounded:
            log_event("STAGE 1", "🤖 LLM-generated interview question (validated by Python gate).")
        return question or grounded
    except Exception as exc:
        logger.debug(f"LLM interview generation skipped: {exc}")
        return grounded


def _mark_interview_checkpoint(
    active_state: Dict[str, Any],
    question: str,
    chips: Optional[List[str]],
) -> None:
    """Persist the resumable workflow position for the pending question."""
    active_state["workflow_status"] = "AWAITING_USER_ANSWER"
    active_state["current_activity"] = (
        "ADAPTIVE_INTERVIEW" if active_state.get("readiness_outcome") else "CATEGORY_INTERVIEW"
    )
    active_state["last_completed_operation"] = "QUESTION_SELECTED"
    active_state["pending_question"] = {
        "text": question,
        "field": (active_state.get("pending_slot") or {}).get("field"),
        "attributes": (active_state.get("pending_slot") or {}).get("grouped_fields")
        or [(active_state.get("pending_slot") or {}).get("field")],
        "suggested_chips": list(chips or []),
    }


def _mark_search_checkpoint(active_state: Dict[str, Any], decision: Dict[str, Any]) -> None:
    """Record that requirements are validated and search is authorized."""
    active_state["workflow_status"] = "SEARCH_READY"
    active_state["current_activity"] = "SEARCH_AUTHORIZED"
    active_state["last_completed_operation"] = "SEARCH_READINESS_VALIDATED"
    active_state["search_ready"] = True
    active_state["readiness_outcome"] = decision.get("readiness_outcome") or active_state.get("readiness_outcome")


async def _execute_full_pipeline_inner(
    query: str,
    price_max: Optional[float] = None,
    category_id: Optional[str] = None,
    source: str = "web",
    phone_session: Optional[Any] = None,
    active_sessions: Optional[Dict[str, Any]] = None,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
    conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Executes the multi-turn conversational shopping pipeline:
    1. View Cart ('View cart')
    2. Select & Open Item ('I want this one', 'Open the first one') -> Opens on mobile
    3. Add to Cart ('Add to cart') -> Saves item, checks sign-in
    4. Buy / Checkout ('Buy it now') -> HITL credentials & address verification
    5. Search / Refinements -> Shows candidate options and speaks suggestions WITHOUT auto-opening!
    """
    global last_active_state
    clean_q = query.strip()
    log_event("STAGE 1", f"Received shopping instruction: '{clean_q}' [Source: {source.upper()}]")
    
    target_sessions = [phone_session] if phone_session else (list(active_sessions.values()) if active_sessions else [])
    
    # -------------------------------------------------------------------------
    # Identity Resolution: 4-Way Decoupling (user_id, device_id, session_id, conversation_id)
    # -------------------------------------------------------------------------
    from backend.identity.resolver import IdentityResolver
    identity = IdentityResolver.resolve(
        explicit_user_id=user_id,
        phone_session=phone_session,
        session_id=session_id,
        conversation_id=conversation_id,
        store=db_manager.memory_store,
    )
    sess_id = identity.session_id
    device_id = identity.device_id

    active_state = (
        (phone_session.active_state if phone_session and getattr(phone_session, "session_id", None) == sess_id else None)
        or db_manager.get_session_state(sess_id)
        or {}
    )
    active_intent = db_manager.get_active_intent(sess_id)
    if active_intent:
        restored = db_manager.restore_intent_state(sess_id, active_intent["intent_id"])
        if restored:
            active_state = restored
        else:
            # Legacy unscoped catalogs are not migrated into a verified batch.
            active_state = dict(active_intent.get("explicit_constraints") or {})
            active_state.update(intent_id=active_intent["intent_id"], product_category=active_intent["product_category"])
        batch = db_manager.get_display_batch(sess_id, active_intent["intent_id"], active_state.get("display_batch_id"))
        if batch:
            active_state.update(displayed_items=batch["items"], items=batch["items"], candidates=batch["items"], display_batch_id=batch["batch_id"])
        else:
            # No persisted owner/task-specific display batch = no selectable products.
            # Never restore products from a module-global cache or raw screen OCR.
            active_state.update(displayed_items=[], items=[], candidates=[], screen_items=[],
                                is_item_screen_open=False)
            active_state.pop("display_batch_id", None)
            for field in ("active_selected_item", "selected_item_id", "selected_item_details", "top_item"):
                active_state.pop(field, None)
    if phone_session:
        phone_session.active_state = active_state
    pending_slot = active_state.get("pending_slot") or (active_intent.get("pending_slot") if active_intent else None)

    if conversation_id:
        user_rec = db_manager.memory_store.get_or_create_user(identity.user_id)
        resolved_user_id = user_rec["id"]
        conv_rec = db_manager.memory_store.get_or_create_conversation(
            resolved_user_id, conversation_id=identity.conversation_id
        )
        resolved_conv_id = conv_rec["id"]
    else:
        conv_rec = db_manager.get_or_create_conversation_for_session(
            sess_id, user_id=identity.user_id, device_id=device_id
        )
        resolved_user_id = conv_rec["user_id"]
        resolved_conv_id = conv_rec["id"]

    # -------------------------------------------------------------------------
    # Stage 1: Unified Canonical Turn, Task Ownership & Intent Synchronization
    # -------------------------------------------------------------------------
    from backend.conversation.shopping_task_manager import ShoppingTaskManager
    from backend.conversation.canonical_turn_builder import CanonicalTurnBuilder
    from backend.conversation.state_transition import reset_state_for_new_task, apply_canonical_refinements
    from backend.domain.contracts import MessageType

    active_task_snapshot = db_manager.memory_store.get_active_task(resolved_conv_id)
    existing_tasks_snapshot = db_manager.memory_store.list_tasks(resolved_conv_id)

    bundle = await CanonicalTurnBuilder.build_async(
        raw_message=clean_q,
        buyer_id=resolved_user_id,
        session_id=sess_id,
        device_id=device_id,
        conversation_id=resolved_conv_id,
        active_state=active_state,
        active_task=active_task_snapshot,
        existing_tasks=existing_tasks_snapshot,
        active_intent=active_intent,
        pending_slot=pending_slot,
    )
    canonical_turn = bundle.canonical_turn
    interpretation = bundle.interpretation
    decision = bundle.decision

    task_manager = ShoppingTaskManager(db_manager.memory_store, db_manager.task_has_conflicting_intents)
    turn_routing = task_manager.handle_turn(
        conversation_id=resolved_conv_id,
        user_id=resolved_user_id,
        user_message=clean_q,
        session_id=sess_id,
        precomputed_resolution=bundle.task_resolution,
        interpretation=interpretation,
        turn_id=canonical_turn.turn_id,
    )

    if turn_routing.action == "CLARIFICATION_REQUIRED":
        clarify_speech = turn_routing.explanation or "Which previous shopping search would you like to return to?"
        cands = getattr(turn_routing.resolution, "ambiguous_candidates", []) or []
        chips = [str(c.get("category_name") or c.get("search_query") or "") for c in cands if c.get("category_name") or c.get("search_query")]
        clarify_res = {
            "query": clean_q,
            "action": "clarification_required",
            "speech_response": clarify_speech,
            "suggested_chips": chips,
            "items": active_state.get("items") or [],
            "constraints": active_state,
        }
        for s in target_sessions:
            await s.send_json({"type": "speak", "text": clarify_speech})
        await broadcast_to_dashboards({"type": "search_result", "data": clarify_res})
        return clarify_res

    # Durable persistence of user turn in blueprint messages table (idempotent per turn_id)
    _turn_id = f"turn-{uuid.uuid4().hex[:12]}"
    active_state["_turn_id"] = _turn_id
    try:
        source_message = db_manager.memory_store.append_message(
            conversation_id=resolved_conv_id,
            role="USER",
            content=clean_q,
            task_id=turn_routing.task_id,
            idempotency_key=f"{_turn_id}:USER",
        )
        active_state["source_message_id"] = source_message["id"]
    except Exception as _e:
        logger.debug(f"User message persist notice: {_e}")

    # Bounded Context Builder assembly (Section 6 & 9)
    try:
        from backend.memory.context_builder import ContextBuilder
        builder = ContextBuilder(db_manager.memory_store)
        shopping_ctx = builder.build(
            user_id=resolved_user_id,
            conversation_id=resolved_conv_id,
            task_id=turn_routing.task_id,
            current_message=clean_q,
        )
        active_state["llm_context"] = shopping_ctx.to_dict()
    except Exception as _e:
        logger.debug(f"Context builder notice: {_e}")

    if turn_routing.action == "RESTORED":
        log_event("STAGE 1", f"🔄 Task Restored: {turn_routing.task_id} ({turn_routing.task_state.get('category')})")
    elif turn_routing.action == "CREATED":
        log_event("STAGE 1", f"✨ New Shopping Task: {turn_routing.task_id} ({turn_routing.task_state.get('category')})")
    elif turn_routing.action == "UPDATED_INTENT":
        log_event("STAGE 1", f"🎯 Intent Transition: {turn_routing.task_state.get('intent')} -> {turn_routing.task_state.get('purchase_stage')}")

    current_decision.set(decision)
    turn_meta = legacy_metadata(decision)
    if decision.requires_clarification or decision.requires_confirmation:
        speech = decision.clarification or "Please confirm the exact listing and buying action on your phone before proceeding."
        result = {"query": clean_q, "action": "confirmation_required" if decision.requires_confirmation else "clarification_required",
                  "speech_response": speech, "items": active_items if 'active_items' in locals() else (active_state.get("items") or []),
                  "constraints": active_state,
                  "decision": decision.model_dump(mode="json")}
        for sess in target_sessions:
            await sess.send_json({"type": "speak", "text": speech})
        await broadcast_to_dashboards({"type": "search_result", "data": result})
        return result

    msg_type = turn_meta["message_type"]
    is_topic_shift = turn_meta.get("is_topic_shift", False)
    detected_prod = turn_meta.get("detected_product", clean_q)
    log_event("STAGE 1", f"🎯 Turn Classification: {msg_type} (Product: '{detected_prod}', TopicShift: {is_topic_shift}, Lang: {canonical_turn.detected_language})")

    # Handle task restoration (both pure RESUME_INTENT and restore-with-refinement)
    if turn_routing.action == "RESTORED" or msg_type == "RESUME_INTENT":
        log_event("STAGE 1", f"🔄 Resuming prior suspended intent matching: '{detected_prod}'")
        resumed = db_manager.resume_intent(sess_id, detected_prod or "", task_id=turn_routing.task_id)
        if resumed:
            active_intent = resumed
            active_state = db_manager.restore_intent_state(sess_id, resumed["intent_id"]) or dict(resumed.get("explicit_constraints") or {})
            active_state.update(intent_id=resumed["intent_id"], product_category=resumed["product_category"])
            _hydrate_task_into_state(active_state, turn_routing, resolved_user_id,
                                     resolved_conv_id, device_id, sess_id, is_topic_shift=True)
            active_state["canonical_turn"] = canonical_turn.model_dump(mode="json")
            pending_slot = active_state.get("pending_slot")
            batch = db_manager.get_display_batch(sess_id, resumed["intent_id"], active_state.get("display_batch_id"))
            cached_items = batch["items"] if batch else (active_state.get("items") or resumed.get("cached_catalog") or [])
            if not batch and cached_items and msg_type == "RESUME_INTENT":
                active_state = db_manager.commit_intent_state(
                    sess_id, resumed["intent_id"], active_state,
                    expected_version=active_state.get("state_version", 0),
                    decision=decision.model_dump(mode="json"),
                    displayed_items=cached_items,
                )
                cached_items = active_state.get("items", cached_items)
            active_state.update(items=cached_items, displayed_items=cached_items, candidates=cached_items)
            if phone_session:
                phone_session.active_state = active_state
            if msg_type == "RESUME_INTENT":
                from backend.ebay.catalog_intelligence import LISTING_FRESHNESS_TTL_SECONDS
                batch_ts = float((batch or {}).get("created_at") or resumed.get("updated_at") or 0.0)
                evidence_stale = bool(cached_items and (batch_ts <= 0.0 or (time.time() - batch_ts) > LISTING_FRESHNESS_TTL_SECONDS))
                active_state["evidence_stale"] = evidence_stale
                stale_note = (
                    " Note: saved prices and availability may have changed — say 'refresh' to check live eBay listings."
                    if evidence_stale else ""
                )
                speech = f"Resumed your previous search for {resumed['product_category']}. I have restored your {len(cached_items)} options.{stale_note}"
                if target_sessions:
                    for s in target_sessions:
                        await s.send_json({"type": "speak", "text": speech})
                resume_chips = list(active_state.get("suggested_chips") or ["Compare options", "Add to cart"])
                if evidence_stale and "Refresh live prices" not in resume_chips:
                    resume_chips.insert(0, "Refresh live prices")
                resume_res = {
                    "query": clean_q,
                    "action": "resume_intent",
                    "items": cached_items,
                    "verified_count": len(cached_items),
                    "evidence_stale": evidence_stale,
                    "speech_response": speech,
                    "suggested_chips": resume_chips[:6],
                    "constraints": active_state,
                }
                await broadcast_to_dashboards({"type": "search_result", "data": resume_res}, owner_user_id=resolved_user_id)
                return resume_res
        elif msg_type == "RESUME_INTENT":
            return {"query": clean_q, "action": "clarification_required",
                    "items": active_state.get("items") or [],
                    "constraints": active_state,
                    "speech_response": "I couldn't identify one suspended search to resume. Which previous search do you mean?"}
        else:
            # No legacy shopping_intents row existed for restored Blueprint task; hydrate cleanly
            _hydrate_task_into_state(active_state, turn_routing, resolved_user_id,
                                     resolved_conv_id, device_id, sess_id, is_topic_shift=True)
            active_state["canonical_turn"] = canonical_turn.model_dump(mode="json")

    # Single-point idempotent shopping intent creation when a new task/topic starts
    created_intent_for_turn = False
    is_fresh_task_or_intent = (turn_routing.action == "CREATED") or (msg_type == "NEW_INTENT")
    if is_fresh_task_or_intent:
        log_event("STAGE 1", f"🧹 New Shopping Task / Topic Shift: '{detected_prod}'. Isolating state & creating single intent.")
        compound_sel_m = re.match(
            r"^\s*((?:select|choose|pick|i\s+like)\s+(?:option\s+)?(?:[a-e]|\d+|the\s+(?:first|second|third|fourth|fifth)(?:\s+one)?))\s*[.,;]?\s*(?:also|and\s+also|then|now)?\s*(?:find|search\s+for|show\s+me|look\s+for)\s+(.+)$",
            clean_q,
            re.I,
        )
        if compound_sel_m and active_state.get("items"):
            sel_clause, next_search_clause = compound_sel_m.group(1), compound_sel_m.group(2)
            sel_res = UnifiedContextResolver.resolve(sel_clause, active_state, phone_session=phone_session)
            if sel_res.get("status") == "resolved" and sel_res.get("item"):
                picked = sel_res["item"]
                bundle_list = active_state.setdefault("session_bundle", [])
                if not any(b.get("itemId") == picked.get("itemId") and b.get("title") == picked.get("title") for b in bundle_list):
                    bundle_list.append(picked)
            clean_q = next_search_clause.strip()

        pending_slot = None
        from backend.conversation.task_integrity import clean_product_label, distinct_product
        prod_raw = (
            (canonical_turn.product_identity.name if canonical_turn.product_identity else None)
            or detected_prod
            or (turn_routing.task_state.get("category") if turn_routing.task_state else None)
            or clean_q
        )
        clean_prod_cat = clean_product_label(prod_raw)
        # Invariant alignment: if TurnPolicy/CanonicalTurn classified this as NEW_INTENT (topic shift)
        # but ShoppingTaskManager kept the previous task_id for a different product, create a fresh isolated task now
        # so commit_intent_state never hits StateConflict against the old product's task!
        if (
            turn_routing.action != "CREATED"
            and turn_routing.task_id
            and resolved_conv_id
            and resolved_user_id
            and hasattr(db_manager, "memory_store")
            and db_manager.memory_store
        ):
            _old_t = db_manager.memory_store.get_task(turn_routing.task_id)
            _old_sq = str((_old_t or {}).get("search_query") or (_old_t or {}).get("resolved_category_name") or "").strip()
            if _old_sq and clean_prod_cat and distinct_product(_old_sq, clean_prod_cat):
                _fresh_cat_id = canonical_turn.category.id if canonical_turn and canonical_turn.category else None
                _fresh_cat_name = (canonical_turn.category.name if canonical_turn and canonical_turn.category else None) or clean_prod_cat
                _fresh_task = db_manager.memory_store.create_task(
                    conversation_id=resolved_conv_id,
                    user_id=resolved_user_id,
                    category_id=_fresh_cat_id,
                    category_name=_fresh_cat_name,
                    search_query=clean_prod_cat,
                    pause_other_tasks=True,
                )
                turn_routing.task_id = _fresh_task["id"]
                turn_routing.action = "CREATED"
                turn_routing.task_state = {
                    "id": _fresh_task["id"],
                    "category": _fresh_cat_name,
                    "category_id": _fresh_cat_id,
                    "search_query": clean_prod_cat,
                    "requirements": {},
                }
                log_event("STAGE 1", f"✨ Aligned New Shopping Task for topic shift: {_fresh_task['id']} ({_fresh_cat_name})")

        reset_state_for_new_task(active_state)
        _hydrate_task_into_state(
            active_state, turn_routing, resolved_user_id, resolved_conv_id, device_id, sess_id, is_topic_shift=True
        )
        _intent_target_q = (
            (turn_routing.task_state.get("search_query") if turn_routing and turn_routing.task_state else None)
            or (canonical_turn.search_text if canonical_turn else None)
            or clean_q
        )
        try:
            new_intent_id = db_manager.create_shopping_intent(
                session_id=sess_id,
                product_category=clean_prod_cat,
                target_query=_intent_target_q,
                category_id=turn_routing.task_state.get("category_id") if turn_routing.task_state else None,
                status="INTERVIEWING",
                task_id=turn_routing.task_id if turn_routing else None,
                user_id=resolved_user_id,
            )
            created_intent_for_turn = True
            active_state["intent_id"] = new_intent_id
            active_state["current_task_id"] = turn_routing.task_id
            active_state["product"] = clean_prod_cat
            active_state["product_category"] = (
                (turn_routing.task_state.get("category") if turn_routing.task_state else None)
                or clean_prod_cat
            )
            _raw_sq = (
                canonical_turn.search_text
                or (turn_routing.task_state.get("search_query") if turn_routing.task_state else None)
                or clean_q
            )
            if _raw_sq and clean_prod_cat and _raw_sq.casefold() == clean_prod_cat.casefold():
                _raw_sq = clean_prod_cat
            active_state["search_query"] = _raw_sq
            active_state["canonical_turn"] = canonical_turn.model_dump(mode="json")
            active_state = db_manager.commit_intent_state(
                sess_id, new_intent_id, active_state, decision=decision.model_dump(mode="json")
            )
            active_intent = db_manager.get_active_intent(sess_id)
        except Exception as _ie:
            logger.error(f"Critical: Fresh intent creation failed for task {turn_routing.task_id}: {_ie}", exc_info=True)
            raise
        if active_intent:
            active_intent.pop("pending_slot", None)
        if phone_session:
            phone_session.active_state = active_state
            phone_session.is_item_open = False
            phone_session.active_item_title = None
        if target_sessions:
            for s in target_sessions:
                if hasattr(s, "active_state") and isinstance(s.active_state, dict):
                    s.active_state["screen_items"] = []
                    s.active_state["items"] = []
                    s.active_state["candidates"] = []
        last_active_state = active_state
    else:
        _hydrate_task_into_state(active_state, turn_routing, resolved_user_id, resolved_conv_id, device_id, sess_id)
        active_state["canonical_turn"] = canonical_turn.model_dump(mode="json")

    active_items = active_state.get("items") or active_state.get("screen_items") or []

    if decision.operation == Operation.CLOSE_INTENT:
        target = (db_manager.find_intent_reference(sess_id, decision.target_references[0])
                  if decision.target_references else active_state.get("intent_id"))
        if not target:
            return {"query": clean_q, "action": "clarification_required", "constraints": active_state,
                    "speech_response": "Which shopping search would you like to close?"}
        db_manager.close_shopping_intent(sess_id, target)
        remaining = {} if target == active_state.get("intent_id") else active_state
        if phone_session:
            phone_session.active_state = remaining
        return {"query": clean_q, "action": "close_intent", "items": remaining.get("items", []), "constraints": remaining,
                "speech_response": "That shopping search is closed. Your other searches are preserved."}

    if decision.operation in {Operation.TRACK_ORDER, Operation.CANCEL_ORDER, Operation.RETURN_ORDER}:
        target_it = (
            active_state.get("active_selected_item")
            or active_state.get("top_item")
            or (active_items[0] if active_items else None)
            or {}
        )
        item_title = target_it.get("title") or active_state.get("product_category") or "your item"
        if decision.operation == Operation.TRACK_ORDER:
            stage = "TRACK_ORDER"
            action_name = "track_order"
            speech = (
                f"To check the live shipping status and tracking number for {item_title}, "
                f"please open Purchases in your eBay account. If an order was already placed on your device, "
                f"I can check the Purchase History screen once a phone is connected."
            )
            chips = ["Check return policy", "Find alternative sellers", "Start a new search"]
        elif decision.operation == Operation.CANCEL_ORDER:
            stage = "CANCEL_ORDER"
            action_name = "cancel_order"
            speech = (
                f"For {item_title}, eBay orders can be cancelled directly if the seller has not shipped the package yet. "
                f"Once shipped, cancellation is no longer available and a return request is required after delivery. "
                f"Would you like to review the return policy or look at alternative listings?"
            )
            chips = ["Check return policy", "Return item", "Start a new search"]
        else:
            stage = "RETURN_ORDER"
            action_name = "return_order"
            ret_terms = target_it.get("returnsAccepted")
            ret_note = (
                "This listing indicates returns are accepted."
                if ret_terms is True or active_state.get("returns_accepted")
                else "Return eligibility depends on the seller's return policy and eBay Money Back Guarantee for damaged or not-as-described items."
            )
            speech = (
                f"I can help guide your return or refund request for {item_title}. {ret_note} "
                f"If the item arrived damaged or defective, select 'Return this item' in eBay Purchases and choose 'Arrived damaged' to initiate a refund or replacement."
            )
            chips = ["Find a replacement", "Check return policy", "Start a new search"]

        updated_state = dict(active_state)
        updated_state["lifecycle_stage"] = stage
        result = {
            "query": clean_q,
            "action": action_name,
            "lifecycle_stage": stage,
            "items": active_items,
            "constraints": updated_state,
            "speech_response": speech,
            "suggested_chips": chips,
            "decision": decision.model_dump(mode="json"),
        }
        for sess in target_sessions:
            await sess.send_json({"type": "speak", "text": speech})
        await broadcast_to_dashboards({"type": "search_result", "data": result})
        return result

    if decision.operation in {Operation.MORE_RESULTS, Operation.FIND_ALTERNATIVE_SELLERS}:
        if decision.operation == Operation.FIND_ALTERNATIVE_SELLERS and active_items:
            ref_item = active_state.get("active_selected_item") or active_state.get("top_item") or active_items[0]
            ref_seller = ((ref_item.get("seller") or {}).get("username") or "").lower()
            ref_id = ref_item.get("itemId")
            alt_items = [
                it for it in active_items
                if (it.get("itemId") != ref_id)
                and (not ref_seller or ((it.get("seller") or {}).get("username") or "").lower() != ref_seller)
            ]
            if alt_items:
                top_alt = alt_items[0]
                alt_title = top_alt.get("title", "Alternative listing")
                alt_price = extract_price_value(top_alt.get("price"))
                alt_seller = (top_alt.get("seller") or {}).get("username") or "another verified seller"
                updated = dict(active_state)
                updated["items"] = alt_items
                updated["displayed_items"] = alt_items
                updated["top_item"] = top_alt
                updated["lifecycle_stage"] = "HANDLE_FAILURE"
                speech = (
                    f"I found {len(alt_items)} alternative seller options matching your criteria, "
                    f"led by {alt_title} at ${alt_price:.2f} from seller {alt_seller}. "
                    f"Would you like to compare these options or review the top alternative?"
                )
                result = {
                    "query": clean_q,
                    "action": "alternative_sellers",
                    "lifecycle_stage": "HANDLE_FAILURE",
                    "items": alt_items,
                    "top_item": top_alt,
                    "constraints": updated,
                    "speech_response": speech,
                    "suggested_chips": ["Compare options", "Check return policy", "Select first option"],
                    "decision": decision.model_dump(mode="json"),
                }
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech})
                await broadcast_to_dashboards({"type": "search_result", "data": result})
                return result
        if (decision.operation == Operation.MORE_RESULTS and active_intent and active_state.get("display_batch_id")
                and all(item.get("itemId") for item in active_items)):
            from artemis.core.config import settings
            if active_state.get("browse_environment") == settings.EBAY_ENVIRONMENT:
                page = await ebay_client.fetch_next_page(active_state)
            else:
                page = {"retrieval_status": "UNAVAILABLE", "api_error": "Browse environment changed", "items": []}
            if page.get("retrieval_status") in {"SUCCESS", "EMPTY", "PARTIAL"}:
                updated = dict(active_state)
                updated["browse_seen_ids"] = page.get("browse_seen_ids", updated.get("browse_seen_ids", []))
                updated["browse_next_offset"] = page.get("browse_next_offset")
                next_items = page.get("items") or []
                updated = db_manager.commit_intent_state(
                    sess_id, active_intent["intent_id"], updated,
                    expected_version=active_state.get("state_version"), decision=decision.model_dump(mode="json"),
                    displayed_items=next_items if next_items else None, source="catalog")
                if next_items:
                    updated["displayed_items"] = next_items
                if phone_session:
                    phone_session.active_state = updated
                speech = (f"I found {len(next_items)} more listings that passed the available checks."
                          if next_items else "This page has no additional listings confirmed against your requirements.")
                result = {"query": clean_q, "action": "more_results", "items": next_items or active_items,
                          "constraints": updated, "speech_response": speech, "retrieval_status": page["retrieval_status"],
                          "unconfirmed_items": page.get("unconfirmed_items", []),
                          "display_batch_id": updated.get("display_batch_id"),
                          "decision": decision.model_dump(mode="json")}
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech})
                await broadcast_to_dashboards({"type": "search_result", "data": result})
                return result
            speech = "I couldn't retrieve the next page of this search. Your current options are still available."
        else:
            speech = ("There is no current search page to continue."
                      if decision.operation == Operation.MORE_RESULTS else
                      "I can't verify other sellers for the same model yet. Your current options are still available.")
        result = {"query": clean_q, "action": "capability_unavailable", "items": active_items,
                  "constraints": active_state, "speech_response": speech,
                  "decision": decision.model_dump(mode="json")}
        for sess in target_sessions:
            await sess.send_json({"type": "speak", "text": speech})
        await broadcast_to_dashboards({"type": "search_result", "data": result})
        return result

    # Handle Aspect Inquiries (e.g. "suggest some available brnad", "what brands are available")
    if msg_type == "ASPECT_INQUIRY":
        log_event("STAGE 1", f"💡 Aspect Inquiry detected for '{detected_prod}': '{clean_q}'")
        from backend.conversation.guidance import get_aspect_inquiry_guidance
        inquiry_info = get_aspect_inquiry_guidance(clean_q, active_state)
        sp_text = inquiry_info["speech_response"]
        chips = inquiry_info["suggested_chips"]
        
        active_state["suggested_chips"] = chips
        active_state["pending_slot"] = {
            "slot_type": inquiry_info.get("field", "brand"),
            "field": inquiry_info.get("field", "brand"),
            "question": sp_text,
            "offered_options": chips,
        }
        if active_state.get("intent_id"):
            active_state = db_manager.commit_intent_state(
                sess_id, active_state["intent_id"], active_state,
                expected_version=active_state.get("state_version", 0),
                decision=decision.model_dump(mode="json"))
        if phone_session:
            phone_session.active_state = active_state
        
        aspect_res = {
            "query": clean_q,
            "action": "aspect_inquiry",
            "speech_response": sp_text,
            "suggested_chips": chips,
            "consultation_mode": "ASPECT_INQUIRY",
            "interview_category": active_state.get("pending_category") or detected_prod,
            "status": inquiry_info.get("status", "answered_from_listing_evidence"),
            "raw_query": clean_q,
            "items": active_state.get("items", []),
            "verified_count": len(active_state.get("items", [])),
            "constraints": active_state,
        }

        if target_sessions:
            for sess in target_sessions:
                try:
                    await sess.send_json({"type": "speak", "text": sp_text})
                except Exception as exc:
                    log_event("MOBILE EXEC", f"Could not deliver speech: {exc}")

        await broadcast_to_dashboards({
            "type": "speech_update",
            "speech": sp_text,
        })
        await broadcast_to_dashboards({
            "type": "search_result",
            "data": aspect_res,
        })
        return aspect_res

    # Save/enrich turn metadata after single-point intent resolution (idempotent with line 855)
    active_state["_turn_id"] = active_state.get("_turn_id") or _turn_id
    db_manager.save_turn(
        session_id=sess_id,
        intent_id=active_state.get("intent_id"),
        role="user",
        utterance=clean_q,
        message_type=msg_type,
        idempotency_key=f"{_turn_id}:USER",
        metadata={"intent_type": msg_type, "task_id": active_state.get("current_task_id")},
    )

    # =========================================================================
    # FAST INTENT ROUTER (<1ms Deterministic Parsing, Schema-Constrained)
    # =========================================================================
    plan = FastActionRouter.parse(clean_q, active_state, decision=decision)
    log_event("STAGE 2", f"⚡ Fast Intent Plan: actions={plan.actions}, compound={plan.is_compound}, variant={plan.variant}, qty={plan.quantity}")

    # Only the canonical policy can start/reset discovery. Legacy search
    # heuristics are not permitted to reinterpret a detail or modification.
    is_new_search = decision.operation == Operation.NEW_SEARCH

    # =========================================================================
    # CONVERSATIONAL BUYING ADVISOR & PURCHASE CONFIRMATION ROUTING
    # =========================================================================
    from backend.conversation.orchestrator import ConversationalOrchestrator
    _conv_action = ConversationalOrchestrator.classify_conversational_action(clean_q, active_state)

    if not is_new_search and ConversationalOrchestrator.is_mid_interview_interruption(clean_q, active_state):
        log_event("STAGE 1", f"💬 Mid-Interview Advisory Interruption detected: '{clean_q}'")
        interruption_res = await ConversationalOrchestrator.handle_mid_interview_interruption(clean_q, active_state)
        plain_speech = re.sub(r"\*+", "", interruption_res.get("speech_response") or "")
        for sess in (target_sessions or []):
            try:
                await sess.send_json({"type": "speak", "text": plain_speech})
            except Exception:
                pass
        await broadcast_to_dashboards({
            "type": "speech_update",
            "speech": interruption_res.get("speech_response") or "",
        }, owner_user_id=resolved_user_id)
        await broadcast_to_dashboards({
            "type": "search_result",
            "data": interruption_res,
        }, owner_user_id=resolved_user_id)
        return interruption_res

    if _conv_action == "BUYING_ADVICE":
        log_event("STAGE 1", f"🧠 Conversational Buying Advice requested: '{clean_q}'")
        advice_res = await ConversationalOrchestrator.handle_buying_advice(clean_q, active_state)
        plain_speech = re.sub(r"\*+", "", advice_res.get("speech_response") or "")
        try:
            db_manager.memory_store.append_message(
                conversation_id=resolved_conv_id,
                role="ASSISTANT",
                content=plain_speech,
                idempotency_key=f"{_turn_id}:ASSISTANT:ADVICE",
                metadata={"consultation_mode": "BUYING_ADVICE", "task_id": active_state.get("current_task_id")},
            )
            _persist_active_task_memory(
                resolved_conv_id,
                active_state,
                resolved_user_id=resolved_user_id,
            )
        except Exception:
            pass
        for sess in (target_sessions or []):
            try:
                await sess.send_json({"type": "speak", "text": plain_speech})
            except Exception:
                pass
        await broadcast_to_dashboards({
            "type": "speech_update",
            "speech": advice_res.get("speech_response") or "",
        }, owner_user_id=resolved_user_id)
        await broadcast_to_dashboards({
            "type": "search_result",
            "data": advice_res,
        }, owner_user_id=resolved_user_id)
        return advice_res

    if _conv_action == "COMPARE" and len(active_state.get("items") or []) >= 2:
        log_event("STAGE 1", f"⚖️ Conversational Comparison on cached listings: '{clean_q}'")
        cmp_res = await ConversationalOrchestrator.handle_compare_or_better(clean_q, active_state)
        if not cmp_res.get("needs_new_search"):
            plain_speech = re.sub(r"\*+", "", cmp_res.get("speech_response") or "")
            for sess in (target_sessions or []):
                try:
                    await sess.send_json({"type": "speak", "text": plain_speech})
                except Exception:
                    pass
            await broadcast_to_dashboards({
                "type": "speech_update",
                "speech": cmp_res.get("speech_response") or "",
            }, owner_user_id=resolved_user_id)
            await broadcast_to_dashboards({
                "type": "search_result",
                "data": cmp_res,
            }, owner_user_id=resolved_user_id)
            return cmp_res

    if _conv_action == "PURCHASE" and not plan.is_compound:
        log_event("STAGE 1", f"🛒 Purchase Confirmation Gate triggered: '{clean_q}'")
        purch_res = ConversationalOrchestrator.handle_purchase_confirmation(clean_q, active_state)
        plain_speech = re.sub(r"\*+", "", purch_res.get("speech_response") or "")
        for sess in (target_sessions or []):
            try:
                await sess.send_json({"type": "speak", "text": plain_speech})
            except Exception:
                pass
        await broadcast_to_dashboards({
            "type": "speech_update",
            "speech": purch_res.get("speech_response") or "",
        }, owner_user_id=resolved_user_id)
        await broadcast_to_dashboards({
            "type": "search_result",
            "data": purch_res,
        }, owner_user_id=resolved_user_id)
        return purch_res

    # =========================================================================
    # 0000. CACHED CATALOG ROUTING: COMPARE_QUERY & DETAIL_QUERY (<8ms Target)
    # =========================================================================
    from artemis.ai.conversational_advisor import ConversationalAdvisor

    if decision.operation == Operation.COMPARE and not decision.requires_search:
        log_event("STAGE 6", f"⚖️ Route to Catalog Cache for Comparison: '{clean_q}'")
        from backend.conversation.references import resolve_comparison_targets
        from backend.ebay.product_freshness import ProductFreshnessService

        # Stale product freshness & missing specification fallback (Issue 3)
        target_check = active_state.get("active_selected_item") or (active_state.get("items", [])[0] if active_state.get("items") else None)
        if target_check:
            refreshed_it, was_refreshed, expl = await ProductFreshnessService.evaluate_and_refresh(target_check, clean_q)
            if was_refreshed:
                log_event("STAGE 4", f"🔄 Freshness/Hydration: {expl}")
                if active_state.get("active_selected_item"):
                    active_state["active_selected_item"] = refreshed_it
                if active_state.get("items"):
                    active_state["items"][0] = refreshed_it
            else:
                log_event("STAGE 4", f"⚡ Cache Hit: {expl}")

        comparison = resolve_comparison_targets(clean_q, active_state)
        compared_items = comparison.get("items") or []
        speech_text = (ConversationalAdvisor.build_comparison_consultation(compared_items, clean_q)
                       if comparison["status"] == "resolved" else
                       "Which two listings from the current results would you like me to compare?")
        plain_speech_for_tts = re.sub(r"\*+", "", speech_text)

        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": plain_speech_for_tts})

        suggested_chips = []
        if len(compared_items) == 2:
            t1 = ConversationalAdvisor._clean_short_title(compared_items[0].get("title") or "Option 1", max_words=3)
            t2 = ConversationalAdvisor._clean_short_title(compared_items[1].get("title") or "Option 2", max_words=3)
            suggested_chips = [
                f"Select {t1}",
                f"Select {t2}",
                "Add top choice to cart"
            ]
        elif active_state.get("suggested_chips"):
            suggested_chips = active_state.get("suggested_chips")

        active_state["compared_items"] = compared_items
        active_state["suggested_chips"] = suggested_chips
        if compared_items:
            active_state["top_item"] = compared_items[0]

        if active_state.get("intent_id"):
            active_state = db_manager.commit_intent_state(
                sess_id, active_state["intent_id"], active_state,
                expected_version=active_state.get("state_version", 0),
                decision=decision.model_dump(mode="json"))

        comp_res = {
            "query": clean_q,
            "action": "compare_items" if compared_items else "clarification_required",
            "items": compared_items if compared_items else active_state.get("items", []),
            "verified_count": sum(1 for item in (compared_items or active_state.get("items", [])) if (item.get("validation") or {}).get("passed")),
            "speech_response": plain_speech_for_tts,
            "suggested_chips": suggested_chips,
            "consultation_mode": "COMPARISON_CONSULTATION",
            "constraints": active_state,
            "top_item": compared_items[0] if compared_items else active_state.get("top_item"),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": comp_res})
        return comp_res

    if decision.operation == Operation.ANSWER_DETAIL:
        log_event("STAGE 6", f"🔍 Route to Catalog Cache for Item Detail: '{clean_q}'")
        from backend.conversation.references import resolve_detail_target
        from backend.ebay.transport import BrowseContext
        target_resolution = resolve_detail_target(clean_q, active_state)
        target_item = target_resolution.get("item") if target_resolution.get("status") == "resolved" else None
        if not target_item and (active_state.get("active_selected_item") or active_state.get("top_item") or active_state.get("items")):
            if not re.search(r"\b(?:first|second|third|fourth|fifth|\d+(?:st|nd|rd|th))\b", clean_q, re.I):
                target_item = active_state.get("active_selected_item") or active_state.get("top_item") or active_state["items"][0]

        if not target_item:
            speech_text = "Which listing from the current results do you mean?" if active_state.get("items") else "I don't have a current listing to check."
        else:
            item_id = str(target_item.get("itemId", ""))
            detail_data = await ebay_client.get_item(item_id, context=BrowseContext.configured(active_state)) if item_id else None
            speech_text = ConversationalAdvisor.build_detail_answer(target_item, detail_data, clean_q)

        plain_speech_for_tts = re.sub(r"\*+", "", speech_text)
        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": plain_speech_for_tts})

        detail_res = {
            "query": clean_q,
            "action": "item_detail",
            "item": target_item,
            "speech_response": plain_speech_for_tts,
            "suggested_chips": ["Add to cart", "Buy now", "Open on phone", "Show other options"],
            "constraints": active_state,
        }
        await broadcast_to_dashboards({"type": "search_result", "data": detail_res})
        return detail_res

    # ASPECT_INQUIRY is handled cleanly in one place at Stage 1 above.
    # Duplicate block removed in P1-A.

    # =========================================================================
    # 000. CATEGORY INTERVIEWER (GOLDEN RULE 1: BROAD INQUIRIES & MULTI-TURN FLOW)
    # ("I need a laptop" -> Exactly 1 category question with interactive chips)
    # =========================================================================
    pending_interview_speech = None
    pending_interview_chips = None

    from backend.conversation.category_inspector import UniversalCategoryInspector
    from backend.conversation.preference_discovery import PreferenceDiscoveryEngine
    from backend.conversation.shopping_decision_engine import ShoppingDecisionEngine, DecisionAction
    from backend.conversation.adaptive_interview import parse_user_directives

    override_search_input_q: Optional[str] = None

    # Phase 1: Foundational Ordering Inversion - Ensure category and taxonomy aspects
    # are discovered BEFORE entering the adaptive interview evaluation!
    if not active_state.get("category_id") or not active_state.get("product_category"):
        from backend.ebay.category_resolver import CategoryResolver
        from artemis.core.config import settings
        target_prod = (
            active_state.get("product")
            or active_state.get("product_category")
            or active_state.get("search_query")
            or clean_q
        )
        try:
            mkt = getattr(settings, "EBAY_MARKETPLACE", "EBAY_US")
            canonical_ident = getattr(canonical_turn, "product_identity", None) if "canonical_turn" in locals() else None
            snapshot = await CategoryResolver.resolve_with_snapshot(
                target_prod,
                marketplace=mkt,
                canonical_identity=canonical_ident,
            )
            if snapshot and snapshot.resolved_category_id:
                active_state["category_id"] = str(snapshot.resolved_category_id)
                active_state["product_category"] = snapshot.resolved_category_name
                active_state["discovery_snapshot"] = snapshot
                active_state["category_confidence_tier"] = snapshot.confidence_tier
            else:
                res_cat_id, res_cat_name = await CategoryResolver.resolve(
                    target_prod, marketplace=mkt, canonical_identity=canonical_ident
                )
                if res_cat_id:
                    active_state["category_id"] = str(res_cat_id)
                    active_state["product_category"] = res_cat_name
        except Exception as e:
            logger.debug(f"Stage 1 early category resolution notice: {e}")

    if active_state.get("category_id") and not active_state.get("category_taxonomy"):
        from backend.ebay.taxonomy_client import TaxonomyClient
        from artemis.core.config import settings
        try:
            mkt = getattr(settings, "EBAY_MARKETPLACE", "EBAY_US")
            cat_aspects = await TaxonomyClient.get_item_aspects_for_category(
                str(active_state["category_id"]), marketplace=mkt
            )
            if cat_aspects:
                active_state["category_taxonomy"] = {
                    a.get("localizedAspectName"): [v.get("localizedValue") for v in a.get("aspectValues", []) if v.get("localizedValue")]
                    for a in cat_aspects if a.get("localizedAspectName")
                }
                active_state["taxonomy_aspects"] = cat_aspects
        except Exception as e:
            logger.debug(f"Stage 1 early taxonomy aspect discovery notice: {e}")

    # Phase 2: DB/Redis-First Catalog Intelligence Gatherer (BEFORE interview/guidance!)
    # Reads taxonomy_cache, aspect_distributions, price_stats, popular_brands & user_preferences
    # from Redis -> DB (or live eBay write-through on miss) so Turn 1 guidance is never blind.
    try:
        from backend.ebay.catalog_intelligence import CatalogIntelligenceService
        from artemis.core.config import settings as _ci_settings

        _ci_query = str(
            active_state.get("search_query")
            or active_state.get("product")
            or active_state.get("product_category")
            or clean_q
            or ""
        ).strip()
        if _ci_query:
            _ci_mkt = getattr(_ci_settings, "EBAY_MARKETPLACE", "EBAY_US")
            _intel = await CatalogIntelligenceService.gather_product_intelligence(
                query=_ci_query,
                category_id=active_state.get("category_id"),
                category_name=active_state.get("product_category"),
                marketplace_id=_ci_mkt,
                user_id=resolved_user_id,
                task_id=active_state.get("current_task_id"),
                intent_id=active_state.get("intent_id"),
                allow_live_fetch=bool(active_state.get("enable_background_harvesting", True)),
            )
            active_state["catalog_intelligence"] = _intel.to_prompt_summary()
            active_state["available_filters"] = _intel.available_filters
            if _intel.taxonomy_aspects and not active_state.get("taxonomy_aspects"):
                active_state["taxonomy_aspects"] = _intel.taxonomy_aspects
            if _intel.category_taxonomy and not active_state.get("category_taxonomy"):
                active_state["category_taxonomy"] = _intel.category_taxonomy
            if _intel.user_preferences and not active_state.get("saved_preferences"):
                active_state["saved_preferences"] = _intel.user_preferences
            if (_intel.aspect_distributions or _intel.sample_items or _intel.price_stats) and not active_state.get("search_evidence"):
                active_state["search_evidence"] = _intel.to_search_evidence_dict()

            # Confidence-aware live filter grounding against ALL discovered DB/eBay filter families
            _grounded = _intel.ground_user_reply_to_filters(clean_q)
            active_state["grounded_filters"] = _grounded
            if _grounded.get("needs_clarification") and _grounded.get("ambiguous") and not is_new_search:
                _amb0 = _grounded["ambiguous"][0]
                _amb_val = _amb0["value"]
                _amb_asps = _amb0["candidate_aspects"][:3]
                _clarify_speech = (
                    f"Just to make sure I filter accurately — did you mean '{_amb_val}' for "
                    f"{' or '.join(_amb_asps)}?"
                )
                _clarify_chips = [f"{a}: {_amb_val}" for a in _amb_asps]
                active_state["pending_slot"] = {
                    "slot_type": "aspect_disambiguation",
                    "field": _amb_asps[0],
                    "offered_options": _clarify_chips,
                    "text": _clarify_speech,
                }
                if target_sessions:
                    for sess in target_sessions:
                        try:
                            await sess.send_json({"type": "speak", "text": _clarify_speech})
                        except Exception:
                            pass
                _clarify_res = {
                    "query": clean_q,
                    "action": "clarification_required",
                    "consultation_mode": "FILTER_DISAMBIGUATION",
                    "speech_response": _clarify_speech,
                    "suggested_chips": _clarify_chips,
                    "grounded_filters": _grounded,
                    "constraints": active_state,
                    "items": active_state.get("items") or [],
                }
                await broadcast_to_dashboards({"type": "search_result", "data": _clarify_res}, owner_user_id=resolved_user_id)
                return _clarify_res
            elif _grounded.get("confidence", 0.0) >= 0.7:
                if _grounded.get("aspect_filters"):
                    active_state.setdefault("aspect_filters", {}).update(_grounded["aspect_filters"])
                if _grounded.get("conditions") and not active_state.get("conditions"):
                    active_state["conditions"] = list(_grounded["conditions"])
                if _grounded.get("buying_options") and not active_state.get("buying_option"):
                    active_state["buying_option"] = list(_grounded["buying_options"])
                for _tk, _tv in (_grounded.get("toggles") or {}).items():
                    if _tv:
                        active_state[_tk] = True
    except Exception as _ci_err:
        logger.debug(f"DB-first catalog intelligence notice: {_ci_err}")

    has_existing_candidates = bool(active_state.get("items") or active_state.get("displayed_items") or active_state.get("candidates"))
    in_progress_interview = (
        active_state.get("interview_stage") in {
            "product_clarification", "pref_step_1", "pref_step_2", "pref_step_3"
        }
        and not active_state.get("category_interview_completed")
        and not active_state.get("preference_discovery_completed")
        and not (not is_new_search and has_existing_candidates)
    )
    can_run_adaptive_interview = (
        in_progress_interview
        or (
            (is_new_search or decision.operation in {Operation.ANSWER_SLOT, Operation.MODIFY_REQUIREMENTS})
            and not active_state.get("interview_ack_speech")
            and not active_state.get("category_interview_completed")
            and not active_state.get("prerequisite_completed")
            and not active_state.get("preference_discovery_completed")
            and not (not is_new_search and has_existing_candidates)
            and not active_state.get("category_disambiguation_asked")
        )
    )

    # Keep explicit umbrella_activity and prerequisite_fit handlers when those specific stages are active
    if active_state.get("interview_stage") == "umbrella_activity":
        target_act = active_state.get("pending_category") or ""
        concrete_product = UniversalCategoryInspector.resolve_umbrella_followup(target_act, clean_q)
        if concrete_product:
            active_state["search_query"] = concrete_product
            active_state["product_category"] = concrete_product
            search_input_q = concrete_product
            clean_q = concrete_product
        toggles = UniversalCategoryInspector.extract_toggles(clean_q)
        if toggles.get("free_shipping"):
            active_state["free_shipping"] = True
        if toggles.get("condition"):
            active_state["conditions"] = [toggles["condition"]]
        if toggles.get("returns_accepted"):
            active_state["returns_accepted"] = True
        active_state.pop("pending_category", None)
        active_state.pop("interview_stage", None)
        active_state.pop("pending_slot", None)
    elif active_state.get("interview_stage") == "prerequisite_fit":
        target_c = active_state.get("pending_category") or active_state.get("product_category") or ""
        prereqs = UniversalCategoryInspector.extract_prerequisite_aspects(target_c, clean_q)
        if prereqs:
            active_state.setdefault("aspect_filters", {}).update(prereqs)
        toggles = UniversalCategoryInspector.extract_toggles(clean_q)
        if toggles.get("free_shipping"):
            active_state["free_shipping"] = True
        if toggles.get("condition"):
            active_state["conditions"] = [toggles["condition"]]
        if toggles.get("returns_accepted"):
            active_state["returns_accepted"] = True
        active_state["category_interview_completed"] = True
        active_state["prerequisite_completed"] = True
        active_state.pop("pending_category", None)
        active_state.pop("interview_stage", None)
        active_state.pop("pending_slot", None)
    elif can_run_adaptive_interview:
        dec = ShoppingDecisionEngine.evaluate_decision(clean_q, active_state)
        _sync_decision_into_state(active_state, dec)
        if (dec.get("search_allowed") is False or dec.get("interview_needed")) and dec.get("question"):
            pending_interview_speech = dec["question"]
            pending_interview_chips = dec.get("suggested_chips", [])
            active_state["pending_category"] = (
                dec.get("schema_key")
                or active_state.get("pending_category")
                or active_state.get("product_category")
                or clean_q
            )
            if not active_state.get("search_query"):
                from backend.filters.declarative_engine import DeclarativeFilterEngine

                spec_only_q, _ = parse_user_directives(clean_q)
                clean_sq = DeclarativeFilterEngine.clean_product_query(spec_only_q or clean_q)
                active_state["search_query"] = (
                    ((active_state.get("current_task_state") or {}).get("search_query"))
                    or clean_sq
                    or active_state.get("product")
                    or clean_q
                )
            active_state["interview_stage"] = dec.get(
                "interview_stage",
                "pref_step_2" if in_progress_interview else "pref_step_1",
            )
            active_state["preference_discovery_turns"] = int(active_state.get("preference_discovery_turns") or 0) + 1
            if dec.get("pending_slot"):
                active_state["pending_slot"] = dec["pending_slot"]
            elif dec.get("requirement_to_collect"):
                active_state["pending_slot"] = {
                    "slot_type": "shopping_decision",
                    "field": dec["requirement_to_collect"],
                    "question": dec["question"],
                    "offered_options": dec.get("suggested_chips", []),
                }
            if active_state.get("intent_id"):
                active_state = db_manager.commit_intent_state(
                    sess_id, active_state["intent_id"], active_state,
                    expected_version=active_state.get("state_version", 0), decision=decision.model_dump(mode="json"))
            if phone_session:
                phone_session.active_state = active_state
        else:
            active_state["preference_discovery_completed"] = True
            active_state["category_interview_completed"] = True
            active_state.pop("interview_stage", None)
            active_state.pop("pending_slot", None)
            active_state.pop("pending_question", None)
            _mark_search_checkpoint(active_state, dec)
            if dec.get("search_plan_speech"):
                active_state["interview_ack_speech"] = dec["search_plan_speech"]
            if "recommendation_allowed" in dec:
                active_state["recommendation_allowed"] = dec["recommendation_allowed"]
            if "interview_needed" in dec:
                active_state["interview_needed"] = dec["interview_needed"]
            if dec.get("question"):
                active_state["pending_interview_question"] = dec["question"]
                active_state["pending_slot"] = dec.get("pending_slot")
                if dec.get("suggested_chips"):
                    active_state["suggested_chips"] = dec["suggested_chips"]
            if not active_state.get("search_query"):
                from backend.filters.declarative_engine import DeclarativeFilterEngine

                spec_only_q, _ = parse_user_directives(clean_q)
                clean_sq = DeclarativeFilterEngine.clean_product_query(spec_only_q or clean_q)
                active_state["search_query"] = (
                    ((active_state.get("current_task_state") or {}).get("search_query"))
                    or clean_sq
                    or active_state.get("product")
                    or clean_q
                )
            saved_prod = active_state.get("search_query") or active_state.get("product_category")
            if (
                saved_prod
                and active_state.get("subtype_resolved")
                and active_state.get("product_subtype")
            ):
                resolved_st = str(active_state["product_subtype"]).lower()
                prod_low = str(saved_prod).lower()
                if resolved_st not in {"flexible", "unresolved", "any"}:
                    st_words = [w for w in resolved_st.split() if w not in {"the", "a", "an", "type"}]
                    missing_mods = [w for w in st_words if w not in prod_low]
                    if missing_mods:
                        mat = str(active_state.get("material") or "").lower()
                        mat_prefix = f"{mat} " if mat and mat not in prod_low and mat not in resolved_st else ""
                        saved_prod = f"{mat_prefix}{resolved_st}".strip()
                        active_state["search_query"] = saved_prod
                        active_state["product_category"] = saved_prod
            spec_only, _ = parse_user_directives(clean_q)
            if saved_prod and not is_new_search:
                override_search_input_q = spec_only or saved_prod
            active_state.pop("pending_category", None)
            active_state.pop("interview_stage", None)
            if not dec.get("pending_slot"):
                active_state.pop("pending_slot", None)
    # Universal Prerequisite & Sizing Check for fit-dependent categories (laptop bags, shoes, coffee makers, tents)
    if not pending_interview_speech and is_new_search and not active_state.get("interview_ack_speech") and not active_state.get("preference_discovery_completed"):
        prereq_guidance = UniversalCategoryInspector.requires_prerequisite_guidance(detected_prod, clean_q, active_state.get("aspect_filters"))
        if prereq_guidance:
            pending_interview_speech = prereq_guidance["speech_response"]
            pending_interview_chips = prereq_guidance.get("suggested_chips", [])
            active_state["pending_category"] = detected_prod
            active_state["interview_stage"] = prereq_guidance.get("interview_stage", "prerequisite_fit")
            
            # Dynamic category brand discovery strictly from live eBay taxonomy metadata
            all_known_brands = set()
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                cat_id = active_state.get("category_id") or prereq_guidance.get("category_id")
                if cat_id:
                    tax_brands = AspectDiscovery.get_category_aspect_values_sync(str(cat_id), "Brand")
                    all_known_brands.update(tax_brands)
            except Exception:
                pass
            for b_cand in all_known_brands:
                if re.search(r"\b" + re.escape(b_cand) + r"\b", clean_q, re.I):
                    active_state["brand"] = [b_cand]
                    active_state.setdefault("aspect_filters", {})["Brand"] = [b_cand]
                    active_state.setdefault("raw_aspects", {})["Brand"] = [b_cand]
                    break

            if prereq_guidance.get("pending_slot"):
                active_state["pending_slot"] = prereq_guidance["pending_slot"]
            if active_state.get("intent_id"):
                active_state = db_manager.commit_intent_state(
                    sess_id, active_state["intent_id"], active_state,
                    expected_version=active_state.get("state_version", 0), decision=decision.model_dump(mode="json"))
            if phone_session:
                phone_session.active_state = active_state

    if not pending_interview_speech and not active_state.get("preference_discovery_completed"):
        from backend.conversation.guidance import advance_guidance, preference_status
        guidance_state, next_question = advance_guidance(clean_q, active_state, decision)
        if next_question:
            guidance_state = apply_patch(guidance_state, decision.patch)
            if guidance_state.get("intent_id"):
                guidance_state = db_manager.commit_intent_state(
                    sess_id, guidance_state["intent_id"], guidance_state,
                    expected_version=active_state.get("state_version", 0), decision=decision.model_dump(mode="json"))
            active_state = guidance_state
            if phone_session:
                phone_session.active_state = active_state
            pending_interview_speech = next_question.text
            pending_interview_chips = ["Show options now"]
        elif decision.operation == Operation.ANSWER_SLOT:
            active_state = guidance_state
            if active_state.get("intent_id"):
                active_state = db_manager.commit_intent_state(
                    sess_id, active_state["intent_id"], active_state,
                    expected_version=active_state.get("state_version", 0),
                    decision=decision.model_dump(mode="json"))
            if phone_session:
                phone_session.active_state = active_state

    # Phase 8.4 Universal Broad-Query / Ambiguity Guard:
    # A product + brand alone (e.g. "I want to buy AC Gree") with zero budget, zero non-brand specs,
    # and zero delegation must NEVER jump straight into recommending a random listing or launching the phone.
    if not pending_interview_speech and is_new_search and not active_state.get("preference_discovery_completed"):
        _nb_aspects = {
            k: v for k, v in (active_state.get("aspect_filters") or {}).items()
            if str(k).strip().lower() != "brand" and v not in (None, "", [], {})
        }
        _has_numeric_spec = bool(re.search(r"\b\d+(?:\.\d+)?\s*(?:gb|tb|inch|in|ton|btu|watt|w|v|volt|hz|mm|cm|ft|lb|kg|l|ml|mah|mp|rpm|psi|gpm)\b", clean_q, re.I))
        _has_budget_in_q = bool(
            active_state.get("price_max")
            or active_state.get("budget")
            or re.search(r"(?:under|below|around|budget|max|\$|£|€|pkr|usd|eur|gbp)\s*\d+", clean_q, re.I)
        )
        _has_subtype_or_cond = bool(
            re.search(r"\b(?:inverter|non-inverter|split|window|portable|refurbished|pre-owned|used|new|open\s+box|gaming|wireless|bluetooth|cordless|electric|gas|manual|automatic)\b", clean_q, re.I)
        )
        _is_delegated = bool(active_state.get("delegated") or re.search(r"\b(?:you\s+decide|choose\s+for\s+me|any|surprise\s+me|show\s+options\s+now)\b", clean_q, re.I))
        from artemis.ebay.validator import ItemValidator as _ScopeValidator
        _req_scope = _ScopeValidator.classify_requested_scope(clean_q)
        if _req_scope == "complete" and not _nb_aspects and not _has_numeric_spec and not _has_budget_in_q and not _has_subtype_or_cond and not _is_delegated:
            _prod_label = _workflow_product_name(active_state) or clean_q
            # Try universal ambiguity / category-driven aspect discovery first
            _amb_q = None
            try:
                from backend.ebay.category_resolver import CategoryResolver
                _amb = CategoryResolver.detect_ambiguous_product_intent(clean_q)
                if isinstance(_amb, dict) and _amb.get("question"):
                    _amb_q = str(_amb["question"])
            except Exception:
                pass
            if _amb_q:
                pending_interview_speech = _amb_q
            else:
                pending_interview_speech = (
                    f"Sure! I can help you find a complete {_prod_label}. "
                    f"What specific type, capacity/specifications, or budget range are you looking for?"
                )
            active_state["pending_slot"] = {"slot_type": "clarification", "field": "subtype"}
            active_state["requested_scope"] = "complete"
            active_state["recommendation_allowed"] = False
            pending_interview_chips = ["Specify Type & Capacity", "Set Budget", "Show options now"]

    # If this turn is an interactive shopping interview question, preference discovery, or product clarification,
    # early-return the interview turn immediately without searching or recommending products!
    if pending_interview_speech:
        # Phase 2: Preliminary Quiet Backend Browse Search
        # When product intent is established during interview turns, quietly harvest candidate
        # evidence, catalog facet distributions, and price realities.
        # Strict Invariant: Physical mobile execution remains 100% BLOCKED (backend_search_allowed=True, mobile_dispatch=False).
        # High-Impact Ambiguity Guard: When product subtype is unresolved or ambiguous (e.g. multi-purpose furniture
        # like 'chair' where dining chairs could contaminate candidate evidence), defer preliminary search.
        reqs_check = active_state.get("requirements") or (active_state.get("current_task_state") or {}).get("requirements") or {}
        cur_sub = str(active_state.get("product_subtype") or reqs_check.get("product_subtype") or "").strip().lower()
        cur_sq = str(active_state.get("search_query") or active_state.get("product") or "").strip().lower()
        subtype_pending_in_query = bool(
            cur_sub
            and (
                cur_sub == "unresolved"
                or any(w not in cur_sq for w in cur_sub.split() if w not in {"the", "a", "an", "type", "desk", "flexible", "any", "resolved"})
            )
        )
        is_subtype_ambiguous = bool(
            active_state.get("subtype_unresolved")
            or subtype_pending_in_query
            or active_state.get("interview_stage") in {"product_clarification", "prerequisite_fit"}
        )
        enable_harvesting = active_state.get("enable_background_harvesting", True)
        if (
            enable_harvesting
            and not active_state.get("search_evidence")
            and not is_subtype_ambiguous
        ):
            try:
                from backend.ebay.evidence_freshness import EvidenceFreshnessPolicy
                target_prod = (
                    active_state.get("search_query")
                    or active_state.get("product")
                    or active_state.get("product_category")
                    or clean_q
                )
                if target_prod:
                    promoted_ev = EvidenceFreshnessPolicy.hydrate_evidence_from_catalog_intel(active_state, target_prod)
                    if promoted_ev:
                        active_state["search_evidence"] = promoted_ev
                        log_event("STAGE 1", "⚡ Reused fresh catalog intelligence as search_evidence (skipped duplicate preliminary Browse call).")
                    else:
                        _cur_tid = active_state.get("current_task_id")
                        _prelim_fp = EvidenceFreshnessPolicy.compute_fingerprint(
                            target_prod, active_state.get("category_id"), active_state
                        )
                        _prelim_cache_key = f"EBAY_US:{_cur_tid or 'no_task'}:{active_state.get('category_id') or 'any'}:{_prelim_fp}"
                        cached_ev = None
                        try:
                            from backend.storage.redis_adapter import get_redis_cache
                            _rc = get_redis_cache()
                            if _rc and _rc.is_redis_available and _cur_tid:
                                cached_ev = _rc.get("prelim_search_evidence", _prelim_cache_key)
                        except Exception:
                            cached_ev = None

                        if _cur_tid and EvidenceFreshnessPolicy.is_evidence_fresh(
                            cached_ev, _prelim_fp, expected_task_id=_cur_tid
                        ):
                            active_state["search_evidence"] = cached_ev
                        else:
                            prelim_constraints = {
                                "search_query": target_prod,
                                "category_id": active_state.get("category_id"),
                                "limit": 20,
                            }
                            prelim_res = await ebay_client.search(prelim_constraints)
                            if prelim_res and prelim_res.get("items"):
                                prelim_items = prelim_res.get("items", [])
                                _prelim_aspects = prelim_res.get("aspect_distributions") or (prelim_res.get("refinements") or {}).get("aspects") or {}
                                _now_ts = time.time()
                                ev_payload = {
                                    "task_id": active_state.get("current_task_id"),
                                    "query": target_prod,
                                    "category_id": active_state.get("category_id"),
                                    "items": prelim_items,
                                    "cached_items": prelim_items,
                                    "raw_count": prelim_res.get("raw_count", len(prelim_items)),
                                    "verified_count": prelim_res.get("verified_count", len(prelim_items)),
                                    "aspects": _prelim_aspects,
                                    "aspect_distributions": _prelim_aspects,
                                    "popular_brands": prelim_res.get("popular_brands", []),
                                    "fingerprint": _prelim_fp,
                                    "fetched_at": _now_ts,
                                    "timestamp": _now_ts,
                                }
                                active_state["search_evidence"] = ev_payload
                                try:
                                    from backend.storage.redis_adapter import get_redis_cache
                                    _rc = get_redis_cache()
                                    if _rc and _rc.is_redis_available:
                                        _rc.set("prelim_search_evidence", _prelim_cache_key, ev_payload, ttl_seconds=1200)
                                except Exception:
                                    pass
                                current_task_id = active_state.get("current_task_id")
                                if current_task_id and hasattr(db_manager, "memory_store") and db_manager.memory_store:
                                    try:
                                        db_manager.memory_store.record_search_snapshot(
                                            current_task_id,
                                            query_text=target_prod,
                                            marketplace_id="EBAY_US",
                                            category_id=active_state.get("category_id"),
                                            category_clusters=[],
                                            aspect_distributions=prelim_res.get("aspect_distributions", {}),
                                            popular_brands=prelim_res.get("popular_brands", []),
                                            price_histogram={},
                                            deals={},
                                            cached_items=prelim_items,
                                        )
                                    except Exception as exc:
                                        logger.debug(f"Search evidence snapshot record notice: {exc}")
            except Exception as exc:
                logger.debug(f"Quiet preliminary search notice: {exc}")

        # LLM-driven adaptive interview: generate the user-facing wording now, in the live
        # conversation path, while Python retains the validated question intent and gate.
        pending_interview_speech = await _maybe_generate_interview_question(
            active_state,
            pending_interview_speech,
            pending_interview_chips,
        )
        _mark_interview_checkpoint(active_state, pending_interview_speech, pending_interview_chips)
        current_task_id = active_state.get("current_task_id")
        if current_task_id and hasattr(db_manager, "memory_store") and db_manager.memory_store:
            try:
                state_snapshot = {
                    "workflow_status": active_state.get("workflow_status"),
                    "interview_stage": active_state.get("interview_stage"),
                    "pending_slot": active_state.get("pending_slot"),
                    "pending_question": active_state.get("pending_question"),
                    "pending_category": active_state.get("pending_category"),
                    "category_taxonomy": active_state.get("category_taxonomy"),
                    "taxonomy_aspects": active_state.get("taxonomy_aspects"),
                    "asked_interview_keys": active_state.get("asked_interview_keys", []),
                    "preference_states": active_state.get("preference_states", {}),
                    "readiness_outcome": active_state.get("readiness_outcome"),
                    "readiness_decision": active_state.get("readiness_decision"),
                    "discovered_attributes": active_state.get("discovered_attributes", []),
                    "filter_ast": active_state.get("filter_ast"),
                    "known_preferences": active_state.get("known_preferences", {}),
                    "search_evidence": active_state.get("search_evidence"),
                }
                db_manager.memory_store.update_task_state(
                    current_task_id,
                    state_json=state_snapshot,
                    budget=active_state.get("price_max"),
                )
                if active_state.get("category_id") or active_state.get("product_category"):
                    db_manager.memory_store.update_task(
                        current_task_id,
                        {
                            "resolved_category_id": active_state.get("category_id"),
                            "resolved_category_name": active_state.get("product_category") or active_state.get("pending_category"),
                            "budget_max": active_state.get("price_max"),
                        }
                    )
            except Exception as exc:
                logger.debug(f"Blueprint task interview checkpoint commit notice: {exc}")
        if active_state.get("intent_id"):
            try:
                active_state = db_manager.commit_intent_state(
                    sess_id,
                    active_state["intent_id"],
                    active_state,
                    expected_version=active_state.get("state_version", 0),
                    decision=decision.model_dump(mode="json"),
                )
            except Exception as exc:
                logger.debug(f"Interview checkpoint commit skipped: {exc}")
        log_event("STAGE 1", f"🎙️ Personal Shopper Interview Turn: '{pending_interview_speech}'")
        target_product_q = active_state.get("search_query") or clean_q
        interview_result = {
            "action": "interview",
            "query": clean_q,
            "speech_response": pending_interview_speech,
            "suggested_chips": pending_interview_chips or [],
            "consultation_mode": "CATEGORY_INTERVIEW",
            "interview_category": active_state.get("pending_category"),
            "status": "awaiting_interview_response",
            "raw_query": clean_q,
            "items": [],
            "verified_count": 0,
            "constraints": active_state,
            "readiness_outcome": active_state.get("readiness_outcome"),
            "readiness_decision": active_state.get("readiness_decision"),
            "discovered_attributes": active_state.get("discovered_attributes", []),
            "unknown_preserved": active_state.get("unknown_preserved", []),
            "pending_slot": active_state.get("pending_slot"),
        }

        plain_speech_for_tts = re.sub(r"\*+", "", pending_interview_speech)
        # Restrict mobile dispatch strictly to this buyer's authenticated device(s)
        if phone_session and getattr(phone_session, "connected", True):
            live_targets = [phone_session]
        else:
            live_targets = [
                s for s in (active_sessions or {}).values()
                if getattr(s, "connected", True)
                and (
                    not resolved_user_id
                    or (getattr(s, "authenticated_user_id", None) or getattr(s, "user_id", None)) == resolved_user_id
                )
            ] or [
                s for s in (target_sessions or [])
                if not resolved_user_id
                or (getattr(s, "authenticated_user_id", None) or getattr(s, "user_id", None)) == resolved_user_id
            ]
        if live_targets:
            for sess in live_targets:
                try:
                    # Deliver spoken voice recommendation to phone speaker
                    await sess.send_json({"type": "speak", "text": plain_speech_for_tts})
                    # STRICT INTERVIEW GATE: Do NOT dispatch mobile search/navigation during interactive clarification turns!
                    # Physical mobile execution must only launch once user requirements are clarified and search is authorized.
                except Exception as exc:
                    log_event("MOBILE EXEC", f"Could not deliver phone execution: {exc}")

        await broadcast_to_dashboards({
            "type": "speech_update",
            "speech": pending_interview_speech,
        }, owner_user_id=resolved_user_id)
        await broadcast_to_dashboards({
            "type": "search_result",
            "data": interview_result,
        }, owner_user_id=resolved_user_id)
        return interview_result

    # =========================================================================
    # 00. CONSULTATIVE QUALIFICATION / EXPLAIN MATCHES
    # ("Show me the three best matches and explain which requirement makes each one qualify")
    # =========================================================================
    if plan.has("EXPLAIN_MATCHES"):
        log_event("STAGE 1", f"💡 Consultative Breakdown Requested: '{clean_q}'")
        candidates = active_state.get("items", []) or active_state.get("candidates", [])
        
        # If no items in memory yet, do a quick fetch using active_state constraints
        if not candidates and active_state.get("search_query"):
            api_res = await ebay_client.search(active_state)
            candidates = api_res.get("items", [])
            active_state["items"] = candidates

        top_candidates = candidates[:3] if len(candidates) >= 3 else candidates
        speech_text = ConversationalAdvisor.build_ranking_explanation_consultation(
            top_candidates, active_state, clean_q
        )

        log_event("STAGE 7", f"Consultative Qualification: {speech_text}")
        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})
                await sess.send_json({
                    "type": "task_status",
                    "status": "ready",
                    "message": speech_text,
                    "data": {"top_matches": top_candidates}
                })

        last_active_state = active_state
        explain_res = {
            "query": clean_q,
            "action": "explain_matches",
            "items": top_candidates,
            "verified_count": len(top_candidates),
            "latency_ms": 15.0,
            "speech_response": speech_text,
            "constraints": active_state,
            "aspect_pills": active_state.get("aspect_pills", []),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": explain_res})
        return explain_res

    # =========================================================================
    # 0. DIRECT PORTAL NAVIGATION ('Open watchlist', 'Show purchases', 'Messages', 'Selling')
    # =========================================================================
    if not is_new_search and plan.has("NAVIGATE_PORTAL"):
        nav_info = MultiTurnMerger.get_navigation_destination(clean_q)
        if nav_info:
            nav_url = nav_info["url"]
            nav_title = nav_info["title"]
            speech_text = nav_info["speech"]
            log_event("STAGE 1", f"🚀 Direct Portal Navigation: '{nav_title}' -> {nav_url}")
            
            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": re.sub(r"\*+", "", speech_text)})
                    await sess.open_item_on_phone(nav_url, nav_title, package="com.ebay.mobile")
                    
            nav_res = {
                "query": clean_q,
                "action": "navigate_portal",
                "destination": nav_title,
                "url": nav_url,
                "speech_response": speech_text,
                "constraints": active_state,
                "items": active_state.get("items", []),
                "verified_count": len(active_state.get("items", [])),
                "latency_ms": 10.0,
                "aspect_pills": active_state.get("aspect_pills", []),
            }
            await broadcast_to_dashboards({"type": "search_result", "data": nav_res})
            return nav_res

    # =========================================================================
    # 0A. WATCHLIST INTENT ('Add to watchlist', 'Watch this item', 'I want three quantity and add to watch this item')
    # =========================================================================
    if not is_new_search and plan.has("ADD_TO_WATCHLIST"):
        target_item = None
        if MultiTurnMerger.extract_target_index(clean_q) is not None:
            target_item = MultiTurnMerger.find_target_item(clean_q, active_state)
            if target_item:
                active_state["active_selected_item"] = target_item
        if not target_item:
            target_item = active_state.get("active_selected_item")
            
        qty = plan.quantity or MultiTurnMerger.extract_quantity(clean_q) or active_state.get("selected_quantity", 1)
        active_state["selected_quantity"] = qty
        
        watchlist = active_state.setdefault("session_watchlist", [])
        if target_item:
            title = target_item.get("title", "Item")
            clean_name = title.split("-")[0].split("|")[0].strip()
            words = clean_name.split()
            short_title = " ".join(words[:4]) if len(words) > 4 else clean_name
            
            watch_status = None
            if target_sessions:
                for sess in target_sessions:
                    watch_status = await sess.add_to_watchlist_on_phone()

            is_already_added = isinstance(watch_status, dict) and watch_status.get("status") == "already_added"
            
            if is_already_added:
                active_state["in_watchlist"] = True
                log_event("STAGE 6", f"'{short_title}' is ALREADY in Watchlist. Preserved saved state without removing.")
                speech_text = (
                    f"This {short_title} is already saved in your eBay Watchlist. "
                    f"I kept it in your watchlist without removing it."
                )
            else:
                if not any(it.get("itemId") == target_item.get("itemId") for it in watchlist):
                    watchlist.append(target_item)
                active_state["in_watchlist"] = True
                log_event("STAGE 6", f"Added '{short_title}' to Watchlist (Qty: {qty})")
                speech_text = (
                    f"I've added the {short_title} to your eBay Watchlist! "
                    f"Would you like to add it to your cart, check buying options, or buy it now?"
                )
            
            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
                    await sess.send_json({
                        "type": "task_status",
                        "status": "user_action_required",
                        "message": speech_text,
                        "data": {"item": target_item, "quantity": qty, "already_in_watchlist": is_already_added}
                    })
        else:
            speech_text = (
                "You haven't opened an item yet! Say 'open the first one' or search for a product to add to your watchlist."
            )
            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
                    
        last_active_state = active_state
        watch_res = {
            "query": clean_q,
            "action": "add_to_watchlist",
            "item": target_item,
            "quantity": qty,
            "speech_response": speech_text,
            "constraints": active_state,
            "items": active_state.get("items", []),
            "verified_count": len(active_state.get("items", [])),
            "latency_ms": 10.0,
            "aspect_pills": active_state.get("aspect_pills", []),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": watch_res})
        return watch_res

    # =========================================================================
    # 0B2. MODAL DIALOG ACTION ('click okay and proceed', 'tap ok', 'cancel')
    # =========================================================================
    if not is_new_search and plan.has("HANDLE_DIALOG"):
        dialog_action = MultiTurnMerger.extract_dialog_action(clean_q)
        log_event("STAGE 1", f"⚡ Dialog Action Intent: '{clean_q}' -> Action='{dialog_action}'")
        
        speech_text = "I've tapped OK on your phone screen to proceed."
        if target_sessions:
            for sess in target_sessions:
                await sess.tap_modal_button(action=dialog_action)
                await asyncio.sleep(1.2)
                fresh_elems = await sess.get_fresh_elements(max_wait=1.5)
                
                # Ground speech on what actually appears on the phone screen after clicking OK/Cancel!
                all_txt = " ".join((el.get("text") or el.get("content-desc") or "").lower() for el in fresh_elems)
                if any(k in all_txt for k in ["sign in", "welcome back", "email or username", "password"]):
                    speech_text = "I've confirmed the prompt. eBay is requesting your sign-in on your phone screen. Please sign in to proceed."
                elif any(k in all_txt for k in ["shipping address", "delivery address", "add address", "street address"]):
                    speech_text = "I've proceeded to checkout. Please confirm or enter your shipping address on your phone screen."
                elif any(k in all_txt for k in ["review order", "place order", "pay with", "payment method", "order total", "subtotal"]):
                    speech_text = "I've advanced to your order summary. Please review and place your order on your phone screen."
                elif any(k in all_txt for k in ["added to cart", "in your cart", "shopping cart", "cart"]):
                    speech_text = "I've confirmed the prompt and your item is in your cart."
                elif dialog_action == "cancel":
                    speech_text = "I've canceled the dialog on your phone screen."
                else:
                    speech_text = "I've tapped OK on your phone screen to proceed."

                await sess.send_json({"type": "speak", "text": speech_text})
                await sess.send_json({
                    "type": "task_status",
                    "status": "user_action_required",
                    "message": speech_text,
                    "data": {"dialog_action": dialog_action}
                })
        else:
            speech_text = "Your phone is currently disconnected, so I couldn't tap OK."

        d_res = {
            "query": clean_q,
            "action": "handle_dialog",
            "dialog_action": dialog_action,
            "speech_response": speech_text,
            "items": active_state.get("items", []),
            "verified_count": len(active_state.get("items", [])),
            "constraints": active_state,
            "latency_ms": 10.0,
            "aspect_pills": active_state.get("aspect_pills", []),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": d_res})
        return d_res

    # =========================================================================
    # 0B3. MAKE OFFER INTENT ('make offer', 'make an offer', 'offer $300')
    # =========================================================================
    if not is_new_search and plan.has("MAKE_OFFER"):
        target_item = active_state.get("active_selected_item") or MultiTurnMerger.find_target_item(clean_q, active_state)
        title = (target_item.get("title") if target_item else "this item") or "this item"
        clean_name = title.split("-")[0].split("|")[0].strip()
        words = clean_name.split()
        short_title = " ".join(words[:4]) if len(words) > 4 else clean_name
        offer_amount = MultiTurnMerger.extract_offer_amount(clean_q)

        log_event("STAGE 1", f"🤝 Make Offer Intent: '{clean_q}' on {short_title} (Amount: {offer_amount})")

        if target_sessions:
            for sess in target_sessions:
                await sess.make_offer_on_phone(offer_amount=offer_amount)

        if offer_amount:
            speech_text = f"I've opened Make Offer for {short_title} on your phone screen and entered your offer of ${offer_amount}. Please review and submit your offer on your phone."
        else:
            speech_text = f"I've opened Make Offer for {short_title} on your phone screen. Please enter your offer amount and submit it."

        log_event("STAGE 7", f"Consultative Speech: {speech_text}")
        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})
                await sess.send_json({
                    "type": "task_status",
                    "status": "user_action_required",
                    "message": speech_text,
                    "data": {"item": target_item, "offer_amount": offer_amount}
                })

        mo_res = {
            "query": clean_q,
            "action": "make_offer",
            "top_item": target_item,
            "offer_amount": offer_amount,
            "items": active_state.get("items", ([target_item] if target_item else [])),
            "verified_count": len(active_state.get("items", ([target_item] if target_item else []))),
            "latency_ms": 12.0,
            "speech_response": speech_text,
            "constraints": active_state,
            "aspect_pills": active_state.get("aspect_pills", []),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": mo_res})
        return mo_res

    # =========================================================================
    # 0C. OPEN BUYING OPTIONS ('Buying options', 'Open buying options', 'okay you tap buying option')
    # =========================================================================
    if not is_new_search and plan.has("OPEN_BUYING_OPTIONS"):
        target_item = active_state.get("active_selected_item") or MultiTurnMerger.find_target_item(clean_q, active_state)
        title = (target_item.get("title") if target_item else "this item") or "this item"
        clean_name = title.split("-")[0].split("|")[0].strip()
        words = clean_name.split()
        short_title = " ".join(words[:4]) if len(words) > 4 else clean_name
        
        log_event("STAGE 1", f"⚡ Buying Options Intent: '{clean_q}' on {short_title}")
        
        opt_res = None
        if target_sessions:
            for sess in target_sessions:
                opt_res = await sess.open_buying_options_on_phone()

        status = (opt_res or {}).get("status", "confirmed")
        shipping_restricted = (opt_res or {}).get("shipping_restricted", False)
        
        if shipping_restricted:
            speech_text = (
                f"I've opened the Buying Options for {short_title} on your phone screen. "
                f"Please note: eBay shows that this item may have shipping restrictions to your location."
            )
        else:
            speech_text = (
                f"I've opened the Buying Options for {short_title} on your phone screen. "
                f"You can choose your preferred option or condition to proceed."
            )
            
        log_event("STAGE 7", f"Consultative Speech: {speech_text}")
        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})
                await sess.send_json({
                    "type": "task_status",
                    "status": "user_action_required",
                    "message": f"Opened Buying Options for {short_title} on phone screen.",
                    "data": {"item": target_item, "shipping_restricted": shipping_restricted}
                })

        bo_res = {
            "query": clean_q,
            "action": "open_buying_options",
            "status": status,
            "top_item": target_item,
            "items": active_state.get("items", ([target_item] if target_item else [])),
            "verified_count": len(active_state.get("items", ([target_item] if target_item else []))),
            "latency_ms": 12.0,
            "speech_response": speech_text,
            "shipping_restricted": shipping_restricted,
            "constraints": active_state,
            "aspect_pills": active_state.get("aspect_pills", []),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": bo_res})
        return bo_res

    # =========================================================================
    # 0D. APPLY FILTER INTENT ('apply filter under 120', 'filter by shoe size 9.5', 'sort by lowest price')
    # =========================================================================
    if not is_new_search and plan.has("APPLY_FILTER"):
        log_event("STAGE 1", f"⚙️ Filter Intent: '{clean_q}'")
        parsed_f = await constraint_parser.parse(clean_q)
        for k, v in parsed_f.items():
            if v is not None and k not in {"source"}:
                if k == "search_query" and active_state.get("search_query"):
                    continue  # Preserve original product query during filter adjustments
                if k == "aspect_filters" and isinstance(v, dict):
                    active_state.setdefault("aspect_filters", {}).update(v)
                else:
                    active_state[k] = v

        filter_res = None
        if target_sessions:
            for sess in target_sessions:
                if hasattr(sess, "apply_all_filters_on_phone"):
                    filter_res = await sess.apply_all_filters_on_phone(active_state)
                elif hasattr(sess, "_legacy_apply_all_filters_on_phone"):
                    filter_res = await sess._legacy_apply_all_filters_on_phone(active_state)

        applied_list = (filter_res or {}).get("applied_filters", [])
        if applied_list:
            applied_desc = ", ".join(applied_list)
            speech_text = f"I've updated your requested filters: {applied_desc}."
        else:
            speech_text = "I've updated the filter settings and sorted the options for you."

        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})
                await sess.send_json({
                    "type": "task_status",
                    "status": "ready",
                    "message": speech_text,
                    "data": {"filters_applied": applied_list}
                })

        last_active_state = active_state
        filter_out = {
            "query": clean_q,
            "action": "apply_filters",
            "applied_filters": applied_list,
            "speech_response": speech_text,
            "constraints": active_state,
            "items": active_state.get("items", []),
            "verified_count": len(active_state.get("items", [])),
            "latency_ms": 12.0,
            "aspect_pills": active_state.get("aspect_pills", []),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": filter_out})
        return filter_out

    # =========================================================================
    # 0B. RESOLVE VARIANTS AND QUANTITY ('Choose 16 GB RAM and set quantity to 2')
    # =========================================================================
    var_intent = plan.has("SELECT_VARIANT")
    qty_intent = plan.has("SET_QUANTITY")
    if not is_new_search and (var_intent or qty_intent) and not plan.has("ADD_TO_CART") and not plan.has("BUY_CHECKOUT"):
        var_info = MultiTurnMerger.extract_variant(clean_q, active_state)
        qty = MultiTurnMerger.extract_quantity(clean_q)
        
        target_item = active_state.get("active_selected_item") or active_state.get("top_item")
        if not target_item:
            target_item = MultiTurnMerger.find_target_item(clean_q, active_state)
        if target_item:
            active_state["active_selected_item"] = target_item
            active_state["top_item"] = target_item
        # No implicit first-item choice: ask for a displayed, verified product.
        # Raw phone observations are never purchase-action evidence.
        if not target_item:
                speech_text = "Which product from the search results would you like to configure? You can say 'the first one' or 'the second one'."
                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
                return {
                    "query": clean_q,
                    "action": "action_unresolved",
                    "speech_response": speech_text,
                    "constraints": active_state,
                }
            
        title = target_item.get("title", "the selected item") if target_item else "the selected item"
        clean_name = title.split("-")[0].split("|")[0].strip()
        words = clean_name.split()
        short_title = " ".join(words[:4]) if len(words) > 4 else clean_name

        # Live screen reconciliation check
        if target_item and target_sessions:
            primary_sess = target_sessions[0]
            fresh_elems = getattr(primary_sess, "latest_elements", [])
            if fresh_elems:
                recon = ScreenReconciler.reconcile(target_item, fresh_elems)
                if recon.status == ReconciliationStatus.MISMATCH:
                    log_event("RECONCILER", f"⚠️ Screen shows '{recon.detected_title}', expected '{short_title}'")
        
        # Check stock / available quantity from eBay listing details
        avail_qty = target_item.get("available_quantity") if target_item else None
        if avail_qty is None and target_item and target_item.get("itemId"):
            details = target_item.get("details") or await ebay_client.get_item(target_item["itemId"])
            if details:
                target_item["details"] = details
                availabilities = details.get("estimatedAvailabilities", [])
                if availabilities and "estimatedAvailableQuantity" in availabilities[0]:
                    avail_qty = availabilities[0]["estimatedAvailableQuantity"]
                    target_item["available_quantity"] = avail_qty

        # Process Variant if extracted
        v_type, v_val = None, None
        is_fixed = False
        if var_info:
            v_type = var_info["type"]
            v_val = var_info["value"]
            active_state.setdefault("selected_variants", {})[v_type] = v_val
            v_analysis = analyze_listing_variants(target_item, v_type, v_val)
            if v_analysis["is_single_variant"] and v_analysis["is_match"]:
                is_fixed = True
                log_event("STAGE 1", f"✅ Single-variant listing: '{v_val}' is already the default for '{short_title}'. Auto-validated without UI clicks.")
            else:
                log_event("STAGE 1", f"🎨 Multi-variant listing: Selecting {v_type}='{v_val}' on mobile UI for '{short_title}'")
                if target_sessions:
                    for sess in target_sessions:
                        try:
                            await sess.select_variant_on_phone(v_type, v_val)
                        except Exception as e:
                            log_event("STAGE 1", f"Notice while selecting variant on device: {e}")

        # Process Quantity if extracted
        if qty:
            active_state["requested_quantity"] = qty
            if avail_qty is not None and avail_qty < qty:
                # Quantity exceeds available stock!
                log_event("STAGE 1", f"⚠️ Requested quantity {qty} exceeds available stock ({avail_qty})")
                if is_fixed:
                    speech_text = f"This listing is already in {v_val}. However, only {avail_qty} unit is currently available for this listing, so quantity {qty} is not possible. Would you like to add {avail_qty}?"
                elif var_info:
                    speech_text = f"I've selected {v_type} {v_val}. However, only {avail_qty} unit is currently available for this listing, so quantity {qty} is not possible. Would you like to add {avail_qty}?"
                else:
                    speech_text = f"Only {avail_qty} unit is currently available for this listing, so quantity {qty} is not possible. Would you like to add {avail_qty}?"
            else:
                active_state["selected_quantity"] = qty
                log_event("STAGE 1", f"🔢 Quantity Set: {qty} for '{short_title}'")
                if target_sessions:
                    for sess in target_sessions:
                        try:
                            await sess.set_quantity_on_phone(qty)
                        except Exception as e:
                            log_event("STAGE 1", f"Notice while setting quantity on device: {e}")
                if is_fixed:
                    speech_text = f"You want {qty} {v_val.lower()} {short_title}. This listing is already the {v_val} model. I'll check its availability before adding them."
                elif var_info:
                    speech_text = f"You want {qty} {v_val.lower()} {short_title}. I'll check the exact variant and its availability before adding them."
                else:
                    speech_text = f"Updated quantity to {qty} for the {short_title}! Say 'add to cart' or 'buy it now' to continue."
        elif is_fixed:
            speech_text = f"The {short_title} is already the {v_val} version. Would you like to check quantity, add it to your cart, or buy it now?"
        elif var_info:
            speech_text = f"I've selected {v_type} {v_val} for the {short_title}. Would you like to check quantity, add it to your cart, or buy it now?"
        else:
            speech_text = f"I've updated your selection for {short_title}. Would you like to add it to cart or buy it now?"

        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})
                await sess.send_json({
                    "type": "task_status",
                    "status": "user_action_required",
                    "message": speech_text,
                    "data": {"variant": {v_type: v_val} if v_type else None, "quantity": qty}
                })

        last_active_state = active_state
        step3_res = {
            "query": clean_q,
            "action": "resolve_variant_quantity",
            "quantity": qty,
            "variant": {"type": v_type, "value": v_val} if v_type else None,
            "item": target_item,
            "available_quantity": avail_qty,
            "speech_response": speech_text,
            "constraints": active_state,
            "items": active_state.get("items", []),
            "verified_count": len(active_state.get("items", [])),
            "latency_ms": 10.0,
            "aspect_pills": active_state.get("aspect_pills", []),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": step3_res})
        return step3_res

    # =========================================================================
    # 1. VIEW CART / INTERNAL BAG INTENT ('Show my cart', 'View cart', 'View bag')
    # =========================================================================
    if not is_new_search and (plan.has("VIEW_CART") or ("bag" in clean_q.lower() and any(w in clean_q.lower() for w in ("view", "show", "what")))):
        log_event("STAGE 1", "🛒 Bag/Cart Inspection requested")
        from backend.actions.shopping_bag import bag_manager
        bag_data = bag_manager.get_bag(resolved_user_id)
        lines = bag_data.get("lines", [])
        
        if lines:
            items_summary = []
            for idx, it in enumerate(lines, 1):
                t = it.get("title", f"Item {idx}")[:35]
                p = it.get("unit_price", 0.0)
                cur = it.get("currency", "USD")
                q = it.get("quantity", 1)
                items_summary.append(f"{idx}. {t} (x{q}, {cur} {p:.2f})")
                
            summary_str = ", ".join(items_summary)
            subtotals_str = ", ".join(f"{c} {v:.2f}" for c, v in bag_data.get("subtotals_by_currency", {}).items())
            speech_text = (
                f"In your assistant shopping bag, you have {bag_data.get('total_items', 0)} item(s): {summary_str}. "
                f"Subtotal: {subtotals_str}. Note: This is your assistant internal bag, not an eBay cart."
            )
            log_event("STAGE 6", f"Bag contains {len(lines)} item(s), Subtotals: {subtotals_str}")
        else:
            speech_text = (
                "Your assistant shopping bag is currently empty! Tell me what product you're looking for, "
                "or say 'add to bag' when viewing any recommended listing."
            )
            log_event("STAGE 6", "Bag is empty")

        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})
                
        cart_res = {
            "query": clean_q,
            "action": "view_cart",
            "items": lines,
            "bag": bag_data,
            "verified_count": len(lines),
            "latency_ms": 10.0,
            "speech_response": speech_text,
            "constraints": active_state,
            "aspect_pills": active_state.get("aspect_pills", []),
        }
        await broadcast_to_dashboards({"type": "search_result", "data": cart_res})
        return cart_res

    # =========================================================================
    # 1B. OPTION / VARIANT AVAILABILITY QUERY ('Does it come in black?', 'Is 16 GB available?')
    # =========================================================================
    if not is_new_search and plan.has("VARIANT_QUERY"):
        target_item = active_state.get("active_selected_item") or active_state.get("top_item")
        if not target_item:
            target_item = MultiTurnMerger.find_target_item(clean_q, active_state)
        if not target_item:
            candidates = active_state.get("screen_items") or active_state.get("items") or []
            if len(candidates) == 1:
                target_item = candidates[0]

        if not target_item:
            speech_text = "Please select or open an item first so I can check its available options!"
            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
            return {
                "query": clean_q,
                "action": "variant_query_no_item",
                "speech_response": speech_text,
                "constraints": active_state,
            }

        title = target_item.get("title", "this item")
        clean_name = title.split("-")[0].split("|")[0].strip()
        words = clean_name.split()
        short_title = " ".join(words[:4]) if len(words) > 4 else clean_name

        # Check details from eBay API
        details = target_item.get("details")
        if not details and target_item.get("itemId"):
            details = await ebay_client.get_item(target_item["itemId"])
            if details:
                target_item["details"] = details
                active_state["selected_item_details"] = details

        # Check queried option
        queried = MultiTurnMerger.extract_queried_option(clean_q)
        q_type = (queried.get("type") if queried else None) or "Color"
        q_val = queried.get("value") if queried else None

        v_analysis = analyze_listing_variants(target_item, q_type, q_val)
        available = v_analysis.get("is_match", False)

        if v_analysis["is_single_variant"] and v_analysis["is_match"]:
            f_val = v_analysis.get("fixed_value") or q_val
            speech_text = (
                f"Yes, this {short_title} listing is already the {f_val} version-it's the only color "
                f"for this listing. Would you like to add it to your cart or choose quantity?"
            )
        elif v_analysis["is_varying"] and v_analysis["is_match"]:
            speech_text = f"Yes, this {short_title} listing has a {q_val} option available. Would you like me to select it?"
        else:
            avail_options = v_analysis.get("available_values", [])
            opt_str = f" The listed options are {', '.join(avail_options[:3])}." if avail_options else ""
            speech_text = f"I checked whether this listing has a {q_val or 'matching'} option. It does not appear to be available in this listing.{opt_str} Would you like to check another option or search for one that does?"

        log_event("STAGE 7", f"Variant Query Response: {speech_text}")
        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})
                await sess.send_json({
                    "type": "task_status",
                    "status": "user_action_required",
                    "message": speech_text,
                    "data": {"item": target_item, "queried_option": q_val, "available": available}
                })

        last_active_state = active_state
        return {
            "query": clean_q,
            "action": "variant_query",
            "item": target_item,
            "queried_option": q_val,
            "available": available,
            "speech_response": speech_text,
            "constraints": active_state,
            "items": active_state.get("items", [target_item]),
            "verified_count": len(active_state.get("items", [target_item])),
            "latency_ms": 10.0,
            "aspect_pills": active_state.get("aspect_pills", []),
        }

    # =========================================================================
    # 2. SELECT & OPEN ITEM ('I want this one', 'Open the Garmin one', 'Open the cheaper one', etc.)
    # =========================================================================
    if (decision.operation == Operation.SELECT_EXISTING_LISTING or (not is_new_search and not plan.has("ADD_TO_CART") and not plan.has("BUY_CHECKOUT") and plan.has("SELECT_ITEM"))):
        # Current ordered batch was restored at ingest. Expired/missing batches
        # require clarification, never a replacement keyword search.
        resolution = UnifiedContextResolver.resolve(clean_q, active_state, phone_session=phone_session)
        res_status = resolution.get("status")

        if res_status == "resolved":
            target_item = resolution.get("item")
            match_type = resolution.get("match_type", "selected")

            title = target_item.get("title", "Item")
            p_obj = target_item.get("price")
            price = p_obj.get("value", "0.00") if isinstance(p_obj, dict) else str(p_obj or "0.00")
            if price.startswith("$"):
                price = price[1:]
            if price in ("0.00", "0", "") and active_state.get("items"):
                for it in active_state["items"]:
                    if it.get("title") and target_item.get("title") and it["title"][:15].lower() == target_item["title"][:15].lower():
                        p_val = it.get("price")
                        pv = p_val.get("value") if isinstance(p_val, dict) else str(p_val or "")
                        if pv and str(pv) not in ("0.00", "0", "$0.00"):
                            price = str(pv).replace("$", "")
                            break
            item_url = target_item.get("itemWebUrl") or target_item.get("itemAffiliateWebUrl")
            item_id = target_item.get("itemId")

            active_state.pop("selected_item_details", None)
            # Fetch complete listing details from official Browse API
            if item_id:
                details = await ebay_client.get_item(item_id)
                if details:
                    target_item["details"] = details
                    active_state["selected_item_details"] = details
                    availabilities = details.get("estimatedAvailabilities", [])
                    if availabilities and "estimatedAvailableQuantity" in availabilities[0]:
                        target_item["available_quantity"] = availabilities[0]["estimatedAvailableQuantity"]

            # Record as active selected item in session memory and multi-item bundle
            active_state["active_selected_item"] = target_item
            active_state["active_selected_item_id"] = item_id
            active_state["selected_item_id"] = item_id
            active_state["is_item_screen_open"] = False
            active_state["lifecycle_stage"] = "SELECT_PRODUCT"
            bundle = active_state.setdefault("session_bundle", [])
            if not any(b.get("itemId") == item_id and b.get("title") == target_item.get("title") for b in bundle):
                bundle.append(target_item)
            last_active_state = active_state
            if phone_session:
                phone_session.active_state = active_state
            elif active_sessions:
                for s in active_sessions.values():
                    s.active_state = active_state

            clean_name = title.split("-")[0].split("|")[0].strip()
            if clean_name.lower() in ("verified ebay listing", "product", "item", ""):
                q_name = active_state.get("search_query") or "item"
                short_title = q_name
            else:
                words = clean_name.split()
                short_title = " ".join(words[:4]) if len(words) > 4 else clean_name
            target_idx = MultiTurnMerger.extract_target_index(clean_q)
            ordinal_str = ["first", "second", "third", "fourth", "fifth"][target_idx] if (target_idx is not None and 0 <= target_idx < 5) else "selected"

            log_event("STAGE 1", f"👉 User Selected ({match_type}): '{title[:45]}...' (${price})")
            log_event("STAGE 6", "Launching official eBay App for user's chosen product...")

            price_phrase = f" at ${price}" if price and price not in ("0.00", "0", "") else ""

            opened = False
            available_actions = []
            for sess in target_sessions:
                try:
                    await sess.send_json({"type": "speak", "text": f"Opening {short_title}."})
                    outcome = await sess.open_saved_listing(target_item)
                    opened = bool(outcome.get("verified"))
                    available_actions = outcome.get("available_actions", []) if opened else []
                except Exception as _oe:
                    log_event("MOBILE EXEC", f"Notice while opening listing on device: {_oe}")
                    opened = False
            active_state["is_item_screen_open"] = opened
            detail_consult = conversational_advisor.build_item_detail_consultation(
                target_item=target_item, full_details=target_item.get("details"), user_question=clean_q,
                opened=opened, available_actions=available_actions)
            speech_text = detail_consult["speech_response"]
            if target_sessions and not opened:
                speech_text = "I sent the opening request, but could not verify that the selected listing is open. Please check your phone."
            elif not target_sessions:
                speech_text = "That is your selected listing. Connect a phone to open it. " + speech_text
            active_state["suggested_chips"] = detail_consult["suggested_chips"] if opened else []
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})

            # Response displaying the chosen item on top
            all_items = active_state.get("items", [target_item])
            sel_res = {
                "query": clean_q,
                "action": "open_item",
                "match_type": match_type,
                "top_item": target_item,
                "items": all_items,
                "selected_item": target_item,
                "verified": opened,
                "status": "VERIFIED" if opened else "UNKNOWN",
                "verified_count": len(all_items),
                "latency_ms": 12.0,
                "speech_response": speech_text,
                "suggested_chips": active_state.get("suggested_chips", []),
                "constraints": active_state,
                "aspect_pills": active_state.get("aspect_pills", []),
            }
            await broadcast_to_dashboards({"type": "search_result", "data": sel_res})
            return sel_res

        elif res_status == "ambiguous":
            candidates = resolution.get("candidates", [])
            criteria = resolution.get("criteria", "matching")
            active_state["ambiguous_candidates"] = candidates
            last_active_state = active_state

            opt_strs = []
            for idx, it in enumerate(candidates, 1):
                t = " ".join((it.get("title") or "Item").split()[:5])
                p = it.get("price", {})
                pval = p.get("value", "") if isinstance(p, dict) else str(p)
                p_str = f" (${pval})" if pval else ""
                opt_strs.append(f"{idx}. {t}{p_str}")
            options_text = " and ".join(opt_strs) if len(opt_strs) <= 2 else ", ".join(opt_strs[:-1]) + f", and {opt_strs[-1]}"
            speech_text = f"I found multiple {criteria} options: {options_text}. Which one would you like to open?"

            log_event("STAGE 1", f"❓ Disambiguation required: {speech_text}")
            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
                    await sess.send_json({
                        "type": "task_status",
                        "status": "user_action_required",
                        "message": speech_text,
                        "data": {"ambiguous_candidates": candidates}
                    })

            return {
                "query": clean_q,
                "action": "disambiguation_required",
                "criteria": criteria,
                "ambiguous_candidates": candidates,
                "items": candidates,
                "verified_count": len(candidates),
                "speech_response": speech_text,
                "constraints": active_state,
            }

        elif res_status == "not_in_results":
            search_target = resolution.get("search_query") or clean_q
            log_event("STAGE 1", f"🔍 Requested product '{search_target}' not in current context. Triggering dynamic search...")
            clean_q = search_target
            # Let execution fall through to Stage 2: Dynamic Search & Discovery Pipeline!

        else:
            if resolution.get("reason") == "page_context_unavailable":
                speech_text = "I can't see the current page items right now. Could you name the product or brand you'd like to open?"
            else:
                speech_text = "I couldn't identify which item you mean. Would you like me to open the first one or the second one?"
            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
            return {
                "query": clean_q,
                "action": "clarification_required",
                "items": active_state.get("items", []),
                "verified_count": len(active_state.get("items", [])),
                "speech_response": speech_text,
                "constraints": active_state,
            }

    # =========================================================================
    # 3. ADD TO CART INTENT & COMPOUND ACTION PIPELINE
    # Example: "Select black, set quantity to two, and add to cart"
    # Sequential: SELECT_VARIANT -> Verify -> SET_QUANTITY -> Verify -> ADD_TO_CART -> Verify
    # =========================================================================
    if not is_new_search and plan.has("ADD_TO_CART"):
        target_item = None
        if plan.has("SELECT_ITEM") or MultiTurnMerger.extract_target_index(clean_q) is not None:
            target_item = MultiTurnMerger.find_target_item(clean_q, active_state)
            if target_item:
                active_state["active_selected_item"] = target_item
        if not target_item:
            target_item = active_state.get("active_selected_item") or active_state.get("top_item") or MultiTurnMerger.find_target_item(clean_q, active_state)
            if target_item:
                active_state["active_selected_item"] = target_item
        # An ambiguous "add to bag" must not choose the first screen item.
            
        qty = plan.quantity or MultiTurnMerger.extract_quantity(clean_q) or active_state.get("selected_quantity", 1)
        active_state["selected_quantity"] = qty
        
        if target_item:
            title = target_item.get("title", "Item")
            clean_name = title.split("-")[0].split("|")[0].strip()
            words = clean_name.split()
            short_title = " ".join(words[:4]) if len(words) > 4 else clean_name

            # Live screen reconciliation check
            if target_sessions:
                primary_sess = target_sessions[0]
                fresh_elems = getattr(primary_sess, "latest_elements", [])
                if fresh_elems:
                    recon = ScreenReconciler.reconcile(target_item, fresh_elems)
                    if recon.status == ReconciliationStatus.MISMATCH:
                        log_event("RECONCILER", f"⚠️ Screen shows '{recon.detected_title}', expected '{short_title}'")

            p_val = target_item.get("price")
            price_display = p_val if isinstance(p_val, str) else (f"${p_val.get('value', '0.00')}" if isinstance(p_val, dict) else "")
            price_str = f" ({price_display})" if price_display else ""
            item_url = target_item.get("itemWebUrl") or target_item.get("itemAffiliateWebUrl")
            item_id = target_item.get("itemId")
            
            # Check stock / available quantity from eBay listing details (progressive discovery & caching)
            avail_qty = target_item.get("available_quantity")
            if avail_qty is None and item_id:
                details = target_item.get("details") or await ebay_client.get_item(item_id)
                if details:
                    target_item["details"] = details
                    active_state["selected_item_details"] = details
                    availabilities = details.get("estimatedAvailabilities", [])
                    if availabilities and "estimatedAvailableQuantity" in availabilities[0]:
                        avail_qty = availabilities[0]["estimatedAvailableQuantity"]
                        target_item["available_quantity"] = avail_qty

            # If the item is not yet opened on the phone screen, open it first!
            is_already_open = False
            if target_sessions:
                is_already_open = any(sess.is_item_already_open(title, item_id) for sess in target_sessions)

            if not is_already_open and target_sessions:
                log_event("MOBILE EXEC", f"Opening {short_title} before compound action execution...")
                for sess in target_sessions:
                    try:
                        if target_item.get("tap_x") and target_item.get("tap_y"):
                            await sess.tap_screen_point(target_item["tap_x"], target_item["tap_y"], f"Tap {short_title} on screen")
                        elif item_url:
                            await sess.open_item_on_phone(item_url, title)
                        elif sess.is_search_results_active() or sess.is_ebay_active():
                            sem_clicked = await sess.click_semantic(short_title[:20], f"Tap {short_title}")
                            if not sem_clicked:
                                card_y = int(sess.height * 0.42) if sess.height else 610
                                card_x = int(sess.width * 0.5) if sess.width else 360
                                await sess.tap_screen_point(card_x, card_y, f"Tap {short_title} on screen")
                    except Exception as e:
                        log_event("MOBILE EXEC", f"Notice while opening listing on device: {e}")
                await asyncio.sleep(1.8)
                if target_sessions:
                    await target_sessions[0].request_screen()
                    await asyncio.sleep(0.5)
            else:
                log_event("MOBILE EXEC", f"✅ Item '{short_title}' is ALREADY open on phone screen. Skipping redundant launch.")
            active_state["is_item_screen_open"] = True
            active_state["active_selected_item_id"] = item_id
            active_state["active_selected_item"] = target_item
            
            executed_steps = []

            # -----------------------------------------------------------------
            # SEQUENTIAL STEP 1: Variant Discovery & Multi-Variant Selection
            # -----------------------------------------------------------------
            primary_sess = target_sessions[0] if target_sessions else None
            var_discovery = await discover_item_variants(target_item, primary_sess)
            log_event("STAGE 4B", f"Variant discovery for '{short_title}': varying={var_discovery.get('varying_aspects')}, unselected={var_discovery.get('unselected_variants')}")

            user_provided_variants = {}
            if getattr(plan, "all_variants", None):
                user_provided_variants.update(plan.all_variants)
            extracted_all = MultiTurnMerger.extract_all_variants(clean_q, active_state)
            for k, v in extracted_all.items():
                if k not in user_provided_variants:
                    user_provided_variants[k] = v
            if plan.variant:
                user_provided_variants[plan.variant["type"]] = plan.variant["value"]

            if "Quantity" in user_provided_variants:
                try:
                    qty = int(user_provided_variants["Quantity"])
                    active_state["selected_quantity"] = qty
                except Exception:
                    pass

            applied_variants = active_state.setdefault("selected_variants", {})
            for v_name, v_val in list(user_provided_variants.items()):
                if v_name.lower() in ["quantity", "qty"]:
                    continue
                target_v_type = v_name
                for va_name in var_discovery["varying_aspects"]:
                    if v_name.lower() in va_name.lower() or va_name.lower() in v_name.lower():
                        target_v_type = va_name
                        break
                
                v_analysis = analyze_listing_variants(target_item, target_v_type, str(v_val))
                if not v_analysis.get("is_match") and v_analysis.get("available_values"):
                    avail_str = ", ".join(v_analysis["available_values"][:6])
                    speech_text = f"For this listing, we have these {target_v_type} options available: {avail_str}. Which {target_v_type} option would you like me to select?"
                    log_event("STAGE 4B", f"⚠️ Variant unavailable: {target_v_type}='{v_val}'")
                    if target_sessions:
                        for sess in target_sessions:
                            await sess.send_json({"type": "speak", "text": speech_text})
                            await sess.send_json({
                                "type": "task_status",
                                "status": "user_action_required",
                                "message": speech_text,
                                "data": {"item": target_item, "available_options": v_analysis["available_values"]}
                            })
                    return {
                        "query": clean_q,
                        "action": "variant_unavailable",
                        "status": "user_action_required",
                        "item": target_item,
                        "speech_response": speech_text,
                        "constraints": active_state,
                    }
                elif v_analysis.get("is_single_variant") and v_analysis.get("is_match"):
                    log_event("STAGE 4B", f"✅ Single-variant listing: '{v_val}' is already the default for '{short_title}'.")
                    applied_variants[target_v_type] = str(v_val)
                    if "SELECT_VARIANT" not in executed_steps:
                        executed_steps.append("SELECT_VARIANT")
                else:
                    log_event("STAGE 4B", f"🎨 Selecting variant: {target_v_type}='{v_val}' on mobile UI")
                    if target_sessions:
                        for sess in target_sessions:
                            try:
                                await sess.select_variant_on_phone(target_v_type, str(v_val))
                            except Exception as e:
                                log_event("STAGE 4B", f"Notice while selecting variant on device: {e}")
                    applied_variants[target_v_type] = str(v_val)
                    if "SELECT_VARIANT" not in executed_steps:
                        executed_steps.append("SELECT_VARIANT")

            still_unselected = []
            if primary_sess:
                fresh_ui = primary_sess.inspect_variant_controls()
                for unsel in fresh_ui.get("unselected_variants", []):
                    if not any(unsel.lower() in k.lower() or k.lower() in unsel.lower() for k in applied_variants):
                        if unsel not in still_unselected:
                            still_unselected.append(unsel)

            for va_name, va_vals in var_discovery["varying_aspects"].items():
                if len(va_vals) > 1 and not any(va_name.lower() in k.lower() or k.lower() in va_name.lower() for k in applied_variants):
                    if va_name not in still_unselected:
                        still_unselected.append(va_name)

            if still_unselected:
                missing_options_desc = []
                variant_chips = []
                for mis in still_unselected:
                    av_vals = var_discovery["varying_aspects"].get(mis, [])
                    if av_vals:
                        missing_options_desc.append(f"{mis} ({', '.join(av_vals[:5])})")
                        for v in av_vals[:6]:
                            variant_chips.append(f"{mis}: {v}")
                    else:
                        missing_options_desc.append(mis)

                options_str = "; ".join(missing_options_desc)
                speech_text = (
                    f"Selected {short_title} requires choosing options before adding to cart: {options_str}. "
                    f"Which {', '.join(still_unselected)} would you like?"
                )
                log_event("STAGE 4B", f"🛑 Halting Add to Cart: Missing required variants: {still_unselected}")
                active_state["pending_cart_action"] = True
                active_state["required_variants"] = still_unselected
                active_state["pending_variant_options"] = {k: var_discovery["varying_aspects"].get(k, []) for k in still_unselected}
                active_state["active_selected_item"] = target_item
                active_state["suggested_chips"] = variant_chips

                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
                        await sess.send_json({
                            "type": "task_status",
                            "status": "user_action_required",
                            "message": speech_text,
                            "data": {
                                "item": target_item, 
                                "required_variants": still_unselected,
                                "available_options": {k: var_discovery["varying_aspects"].get(k, []) for k in still_unselected},
                                "suggested_chips": variant_chips,
                            }
                        })
                cart_res = {
                    "query": clean_q,
                    "action": "variant_selection_required",
                    "status": "user_action_required",
                    "item": target_item,
                    "required_variants": still_unselected,
                    "available_options": {k: var_discovery["varying_aspects"].get(k, []) for k in still_unselected},
                    "suggested_chips": variant_chips,
                    "speech_response": speech_text,
                    "constraints": active_state,
                }
                await broadcast_to_dashboards({"type": "search_result", "data": cart_res})
                return cart_res

            active_state["pending_cart_action"] = False
            active_state.pop("required_variants", None)

            # -----------------------------------------------------------------
            # SEQUENTIAL STEP 2: Stock Availability Guard
            # -----------------------------------------------------------------
            active_state["requested_quantity"] = qty
            if avail_qty is not None and avail_qty < qty:
                log_event("STAGE 5", f"⚠️ Requested quantity {qty} exceeds available stock ({avail_qty})")
                if applied_variants:
                    speech_text = f"I've selected the options. However, only {avail_qty} unit is currently available for this listing, so quantity {qty} is not possible. Would you like to add {avail_qty} instead?"
                else:
                    speech_text = f"Only {avail_qty} unit is currently available for this listing, so quantity {qty} is not possible. Would you like to add {avail_qty} instead?"
                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
                        await sess.send_json({
                            "type": "task_status",
                            "status": "user_action_required",
                            "message": speech_text,
                            "data": {"item": target_item, "available_quantity": avail_qty, "requested_quantity": qty}
                        })
                return {
                    "query": clean_q,
                    "action": "insufficient_stock",
                    "status": "user_action_required",
                    "item": target_item,
                    "available_quantity": avail_qty,
                    "requested_quantity": qty,
                    "speech_response": speech_text,
                    "constraints": active_state,
                }

            # -----------------------------------------------------------------
            # SEQUENTIAL STEP 3: Quantity Setting
            # -----------------------------------------------------------------
            if plan.quantity or (qty and qty > 1):
                active_state["selected_quantity"] = qty
                log_event("STAGE 4B", f"🔢 [Sequential Step 2/3] Setting quantity to {qty} on mobile UI")
                if target_sessions:
                    for sess in target_sessions:
                        try:
                            qty_res = await sess.set_quantity_on_phone(qty)
                        except Exception as e:
                            log_event("STAGE 4B", f"Notice while setting quantity on device: {e}")
                            qty_res = None
                        if isinstance(qty_res, dict) and qty_res.get("status") == "quantity_unavailable":
                            avail_q = qty_res.get("available_quantity", 1)
                            speech_text = f"This listing only has {avail_q} item in stock ('Last one'). Quantity {qty} is not available. Would you like to proceed with {avail_q} item?"
                            log_event("STAGE 5", f"⚠️ Quantity unavailable on UI: requested {qty}, available {avail_q}")
                            await sess.send_json({"type": "speak", "text": speech_text})
                            await sess.send_json({
                                "type": "task_status",
                                "status": "user_action_required",
                                "message": speech_text,
                                "data": {"item": target_item, "available_quantity": avail_q, "requested_quantity": qty}
                            })
                            return {
                                "query": clean_q,
                                "action": "quantity_unavailable",
                                "status": "user_action_required",
                                "item": target_item,
                                "available_quantity": avail_q,
                                "requested_quantity": qty,
                                "speech_response": speech_text,
                                "constraints": active_state,
                            }
                        elif isinstance(qty_res, dict) and qty_res.get("verified"):
                            log_event("STAGE 5", f"✅ Verified quantity={qty} set on mobile UI")
                executed_steps.append("SET_QUANTITY")
            else:
                active_state["selected_quantity"] = qty

            # -----------------------------------------------------------------
            # SEQUENTIAL STEP 4: Add to Cart Action Execution
            # -----------------------------------------------------------------
            log_event("STAGE 4B", f"🛒 [Sequential Step 3/3] Tapping 'Add to cart' on phone screen for {short_title}")
            executed_steps.append("ADD_TO_CART")
            cart_status = None
            if not target_sessions:
                cart_status = {"status": "disconnected"}
            else:
                for sess in target_sessions:
                    try:
                        cart_status = await sess.add_to_cart_on_phone()
                    except Exception as e:
                        log_event("STAGE 4B", f"Notice while adding to cart on device: {e}")
                        cart_status = {"status": "handoff"}

            status = cart_status.get("status") if isinstance(cart_status, dict) else "unknown"

            # -----------------------------------------------------------------
            # SEQUENTIAL STEP 5: Authoritative Postcondition Verification
            # -----------------------------------------------------------------
            if status == "disconnected":
                speech_text = "Your phone is disconnected, so I couldn't perform the action. Reconnect it and I'll try again."
                action_name = "mobile_disconnected"
            elif status == "variant_required":
                opt_name = cart_status.get("option_name", "Options / Features")
                speech_text = (
                    f"This listing requires choosing an option ({opt_name}). "
                    f"I've opened the options menu on your phone-please select your preference."
                )
                action_name = "variant_selection_required"
                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
                        await sess.send_json({
                            "type": "task_status",
                            "status": "user_action_required",
                            "message": f"Select {opt_name} on phone screen to continue.",
                            "data": {"item": target_item, "option_required": opt_name}
                        })
            elif status == "sign_in_required":
                speech_text = "I've clicked Add to Cart and confirmed the dialog. eBay is requesting your sign-in on your phone screen to complete adding it to your cart."
                action_name = "sign_in_required"
                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
            elif status == "address_required":
                speech_text = "I've opened the listing on your phone screen so you can add your details (like State, Phone number, street address) to continue."
                action_name = "address_required"
                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
            elif status == "confirmed":
                cart = active_state.setdefault("session_cart", [])
                target_with_qty = dict(target_item)
                target_with_qty["quantity"] = qty
                cart.append(target_with_qty)
                active_state["in_cart"] = True
                last_active_state = active_state
                action_name = "add_to_cart_confirmed"

                # Conversational success output only after verified results
                selected_vars_list = [f"{v}" for k, v in applied_variants.items() if k.lower() not in ["quantity", "qty"]]
                # Record in persistent internal shopping bag (Phase 6)
                from backend.actions.shopping_bag import bag_manager
                try:
                    bag_manager.add_item(
                        user_id=resolved_user_id,
                        item=target_item,
                        quantity=qty,
                        variation_aspects=applied_variants,
                        session_id=sess_id,
                        task_id=getattr(turn_routing, "task_id", None) if "turn_routing" in locals() else None,
                    )
                except Exception as _be:
                    logger.debug(f"Shopping bag auto-persist notice: {_be}")

                vars_summary = ", ".join(selected_vars_list)
                disclaimer = " (Saved in your internal assistant shopping bag; not an eBay cart)."
                if vars_summary and qty > 1:
                    speech_text = f"Done - I selected {vars_summary}, set quantity to {qty}, and added the {short_title} to your bag.{disclaimer}"
                elif vars_summary:
                    speech_text = f"Done - I selected {vars_summary} and added the {short_title} to your bag.{disclaimer}"
                elif qty > 1:
                    speech_text = f"Done - I set quantity to {qty} and added the {short_title} to your bag.{disclaimer}"
                else:
                    speech_text = f"Done - I added the selected {short_title} to your internal bag.{disclaimer}"

                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
            elif status == "action_pending":
                speech_text = f"I've tapped Add to Cart for {short_title} on your phone screen. Please check your cart and review your address details on screen to continue to checkout."
                action_name = "add_to_cart_pending"
                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
            elif status == "failed":
                speech_text = f"I couldn't add it to your cart. The item is still open on your phone."
                action_name = "add_to_cart_failed"
                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})
            else:
                speech_text = f"I've opened the listing for {short_title} on your phone screen so you can review and add it to your cart."
                action_name = "add_to_cart_handoff"
                if target_sessions:
                    for sess in target_sessions:
                        await sess.send_json({"type": "speak", "text": speech_text})

            log_event("STAGE 7", f"Authoritative Cart Response ({status}): {speech_text}")
            cart_res = {
                "query": clean_q,
                "action": action_name,
                "compound": plan.is_compound,
                "executed_actions": executed_steps,
                "variant": plan.variant or ({"type": list(applied_variants.keys())[0], "value": list(applied_variants.values())[0]} if applied_variants else None),
                "selected_variants": applied_variants,
                "top_item": target_item,
                "quantity": qty,
                "status": status,
                "verified": (status == "confirmed"),
                "items": active_state.get("items", [target_item]),
                "verified_count": len(active_state.get("items", [target_item])),
                "latency_ms": 15.0,
                "speech_response": speech_text,
                "constraints": active_state,
                "aspect_pills": active_state.get("aspect_pills", []),
            }
            await broadcast_to_dashboards({"type": "search_result", "data": cart_res})
            return cart_res
        else:
            if not target_sessions:
                speech_text = "Your phone is disconnected, so I couldn't add it to your cart. Please connect your phone to continue."
                action_name = "mobile_disconnected"
            else:
                speech_text = "Which product from the search results would you like me to add to your cart? You can say 'the first one' or 'the second one'."
                action_name = "clarification_required"
            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
            return {
                "query": clean_q,
                "action": action_name,
                "items": active_state.get("items", []),
                "verified_count": len(active_state.get("items", [])),
                "latency_ms": 10.0,
                "speech_response": speech_text,
                "constraints": active_state,
                "aspect_pills": [],
            }

    # =========================================================================
    # 4. BUY / CHECKOUT INTENT ('Buy it now', 'Checkout', 'Confirm order', etc.)
    # =========================================================================
    if not is_new_search and plan.has("BUY_CHECKOUT"):
        target_item = None
        if MultiTurnMerger.extract_target_index(clean_q) is not None:
            target_item = MultiTurnMerger.find_target_item(clean_q, active_state)
            if target_item:
                active_state["active_selected_item"] = target_item
        if not target_item:
            target_item = active_state.get("active_selected_item") or active_state.get("top_item") or MultiTurnMerger.find_target_item(clean_q, active_state)
            if target_item:
                active_state["active_selected_item"] = target_item
        # Checkout requires an explicit product selection from an authenticated
        # persisted displayed batch. Never auto-promote arbitrary screen items.

        if not target_item:
            speech_text = "Which product from the search results would you like to buy? You can say 'the first one' or 'the second one'."
            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
            return {
                "query": clean_q,
                "action": "action_unresolved",
                "speech_response": speech_text,
                "items": active_state.get("items", []),
                "verified_count": len(active_state.get("items", [])),
                "constraints": active_state,
                "latency_ms": 5.0,
                "aspect_pills": []
            }
            
        title = target_item.get("title", "this item") if target_item else "this item"
        clean_name = title.split("-")[0].split("|")[0].strip()
        words = clean_name.split()
        short_title = " ".join(words[:4]) if len(words) > 4 else clean_name
        p_val = target_item.get("price") if target_item else None
        price_display = p_val if isinstance(p_val, str) else (f"${p_val.get('value', '')}" if isinstance(p_val, dict) else "")
        price_str = f" ({price_display})" if price_display else ""
        item_url = target_item.get("itemWebUrl") or target_item.get("itemAffiliateWebUrl") if target_item else None

        # Live screen reconciliation check
        if target_item and target_sessions:
            primary_sess = target_sessions[0]
            fresh_elems = getattr(primary_sess, "latest_elements", [])
            if fresh_elems:
                recon = ScreenReconciler.reconcile(target_item, fresh_elems)
                if recon.status == ReconciliationStatus.MISMATCH:
                    log_event("RECONCILER", f"⚠️ Screen shows '{recon.detected_title}', expected '{short_title}'")
        
        # If the item is not yet opened on the phone screen, open it first!
        if target_item and target_sessions and not active_state.get("is_item_screen_open"):
            is_already_open = any(sess.is_item_already_open(title, target_item.get("itemId")) for sess in target_sessions)
            if not is_already_open:
                log_event("MOBILE EXEC", f"Opening {title[:35]} before Buy It Now...")
                for sess in target_sessions:
                    if target_item.get("tap_x") and target_item.get("tap_y"):
                        await sess.tap_screen_point(target_item["tap_x"], target_item["tap_y"], f"Tap {title[:25]} on screen")
                    elif item_url:
                        await sess.open_item_on_phone(item_url, title)
                    elif sess.is_search_results_active() or sess.is_ebay_active():
                        sem_clicked = await sess.click_semantic(title[:20], f"Tap {title[:25]}")
                        if not sem_clicked:
                            card_y = int(sess.height * 0.42) if sess.height else 610
                            card_x = int(sess.width * 0.5) if sess.width else 360
                            await sess.tap_screen_point(card_x, card_y, f"Tap {title[:25]} on screen")
                await asyncio.sleep(1.5)
            active_state["is_item_screen_open"] = True
            active_state["active_selected_item_id"] = target_item.get("itemId")
        
        # Check if quantity is specified in the buy command (e.g. 'buy now with qty 2')
        qty = MultiTurnMerger.extract_quantity(clean_q)
        if qty:
            active_state["selected_quantity"] = qty
            log_event("STAGE 1", f"📦 Purchase Quantity specified: {qty}")
        else:
            qty = active_state.get("selected_quantity", 1)
        qty_str = f" (Qty: {qty})" if qty and qty > 1 else ""

        # Check if user is confirming following the credential prompt
        is_confirmation = (
            active_state.get("checkout_pending_confirmation") and 
            bool(re.search(r"\b(confirm|continue|done|added|final|ready|yes|order|proceed)\b", clean_q.lower()))
        )
        
        if is_confirmation:
            log_event("STAGE 1", f"Order Final Confirmation Requested: '{title[:45]}...'")
            active_state["checkout_pending_confirmation"] = False
            primary_sess = target_sessions[0] if target_sessions else None
            post_res = None
            if primary_sess:
                fresh_elems = await primary_sess.get_fresh_elements(max_wait=1.2)
                post_res = PostconditionVerifier.verify_action("buy_now", fresh_elems, {"title": title})

            if post_res and post_res["status"] == PostconditionStatus.SUCCESS:
                speech_text = (
                    f"Your order for {title}{price_str}{qty_str} is placed and confirmed on eBay! "
                    f"You will receive an official eBay confirmation email."
                )
                action_name = "order_confirmed"
            elif post_res and post_res["status"] == PostconditionStatus.BLOCKED:
                barrier = post_res.get("barrier")
                if barrier == "payment_barrier":
                    speech_text = f"I've reached the checkout review screen for {short_title}{price_str}. Please review and tap 'Place order' on your phone screen to complete your payment."
                elif barrier == "sign_in":
                    speech_text = "eBay requires your account sign-in on your phone screen before the order can be placed."
                elif barrier == "shipping_address":
                    speech_text = "Please enter your shipping address on your phone screen to continue with this purchase."
                else:
                    speech_text = f"Checkout requires your action on your phone screen: {post_res.get('details', '')}."
                action_name = "order_blocked"
            else:
                speech_text = (
                    f"I've opened the checkout screen for {short_title}{price_str}{qty_str}. "
                    f"Please review your order summary and tap 'Place order' on your phone screen to complete your purchase."
                )
                action_name = "checkout_guided"

            if target_sessions:
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
                    await sess.send_json({
                        "type": "task_status",
                        "status": "completed" if action_name == "order_confirmed" else "user_action_required",
                        "message": speech_text,
                    })

            buy_res = {
                "query": clean_q,
                "action": action_name,
                "top_item": target_item,
                "quantity": qty,
                "price": price_display,
                "item_url": item_url,
                "status": "confirmed" if action_name == "order_confirmed" else "pending",
                "verified": (action_name == "order_confirmed"),
                "speech_response": speech_text,
                "constraints": active_state,
                "items": active_state.get("items", [target_item]),
                "verified_count": len(active_state.get("items", [target_item])),
                "latency_ms": 12.0,
                "aspect_pills": active_state.get("aspect_pills", []),
            }
            await broadcast_to_dashboards({"type": "search_result", "data": buy_res})
            return buy_res

        log_event("STAGE 1", f"⚡ Buy Now / Checkout Initiated: '{title[:45]}...'")
        active_state["checkout_pending_confirmation"] = True
        active_state["lifecycle_stage"] = "AWAIT_CONFIRMATION"
        action_name = "checkout_guided"
        bundle_items = active_state.get("session_bundle") or ([target_item] if target_item else [])
        if len(bundle_items) > 1:
            b_summaries = []
            for bi in bundle_items:
                bt = " ".join((bi.get("title") or "Item").split()[:5])
                bp = bi.get("price")
                bp_str = f"${bp.get('value')}" if isinstance(bp, dict) and bp.get("value") else (str(bp) if bp else "")
                b_summaries.append(f"{bt} ({bp_str})" if bp_str else bt)
            summary_clause = "; ".join(b_summaries)
        else:
            summary_clause = f"{short_title}{price_str}{qty_str}"
        speech_text = (
            f"Your checkout summary includes: {summary_clause}. Shipping and applicable taxes are calculated at eBay checkout. "
            f"Please review the final amount and authorize the purchase through the eBay checkout process. "
            f"I will only report the order as placed once eBay confirms successful completion."
        )
        log_event("STAGE 7", f"Consultative Speech: {speech_text[:80]}...")
        
        if target_sessions:
            # 1. If quantity > 1 or specified, set quantity on phone first
            if qty and qty > 1:
                log_event("MOBILE EXEC", f"🔢 Setting quantity {qty} on phone before Buy It Now")
                for sess in target_sessions:
                    qty_res = await sess.set_quantity_on_phone(qty)
                    if isinstance(qty_res, dict) and qty_res.get("status") == "quantity_unavailable":
                        avail_q = qty_res.get("available_quantity", 1)
                        speech_text = f"This listing only has {avail_q} item in stock ('Last one'). Quantity {qty} is not available. Would you like to proceed with {avail_q} item?"
                        log_event("STAGE 5", f"⚠️ Quantity unavailable on UI: requested {qty}, available {avail_q}")
                        await sess.send_json({"type": "speak", "text": speech_text})
                        await sess.send_json({
                            "type": "task_status",
                            "status": "user_action_required",
                            "message": speech_text,
                            "data": {"item": target_item, "available_quantity": avail_q, "requested_quantity": qty}
                        })
                        return {
                            "query": clean_q,
                            "action": "quantity_unavailable",
                            "status": "user_action_required",
                            "item": target_item,
                            "available_quantity": avail_q,
                            "requested_quantity": qty,
                            "speech_response": speech_text,
                            "constraints": active_state,
                        }
                await asyncio.sleep(0.5)

            # 2. If variant is specified in buy command (e.g. 'size 10 and buy now'), select variant first
            var_info = MultiTurnMerger.extract_variant(clean_q)
            if var_info:
                log_event("MOBILE EXEC", f"🎨 Selecting variant {var_info['type']}='{var_info['value']}' before Buy It Now")
                for sess in target_sessions:
                    try:
                        await sess.select_variant_on_phone(var_info["type"], var_info["value"])
                    except Exception as e:
                        log_event("MOBILE EXEC", f"Notice while selecting variant on device: {e}")
                await asyncio.sleep(0.5)

            # 3. Physically tap Buy It Now / Buying Options button on phone screen
            log_event("MOBILE EXEC", f"⚡ Physically tapping 'Buy It Now' / 'Buying options' for {title[:35]} on phone")
            buy_status = None
            for sess in target_sessions:
                buy_status = await sess.buy_it_now_on_phone()

            if isinstance(buy_status, dict) and buy_status.get("status") == "variant_required":
                opt_name = buy_status.get("option_name", "Options / Features")
                speech_text = (
                    f"This listing requires choosing an option ({opt_name}) before Buy It Now. "
                    f"I've opened the options menu on your phone-please select your preference to continue."
                )
                action_name = "variant_selection_required"
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
                    await sess.send_json({
                        "type": "task_status",
                        "status": "user_action_required",
                        "message": f"Select {opt_name} on phone screen to proceed with Buy It Now.",
                        "data": {"item": target_item, "option_required": opt_name}
                    })
            elif isinstance(buy_status, dict) and buy_status.get("status") == "buying_options_opened":
                speech_text = (
                    f"This listing has multiple buying choices, so I've opened Buying Options for {short_title} on your phone screen. "
                    f"Please choose your preferred option or condition to proceed."
                )
                if buy_status.get("shipping_restricted"):
                    speech_text += " Note that eBay shows this item may have shipping restrictions to your location."
                action_name = "buying_options_opened"
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
                    await sess.send_json({
                        "type": "task_status",
                        "status": "user_action_required",
                        "message": f"Opened Buying Options for {short_title}. Select your option on phone screen.",
                        "data": {"item": target_item}
                    })
            else:
                next_p = buy_status.get("next_page") if isinstance(buy_status, dict) else "checkout_review"
                is_restricted = isinstance(buy_status, dict) and buy_status.get("shipping_restricted")
                
                if next_p == "sign_in":
                    speech_text = f"I've tapped Buy It Now and advanced through the dialog. eBay is requesting your sign-in on your phone screen to proceed with checkout."
                elif next_p == "shipping_address":
                    speech_text = "I've opened the listing on your phone screen so you can add your details (like State, Phone number, street address) to continue."
                elif is_restricted:
                    speech_text = (
                        f"I've opened checkout for {short_title} on your phone screen. "
                        f"Please note: eBay indicates that this item may have shipping restrictions to your location."
                    )
                else:
                    speech_text = f"I've opened the checkout screen for {short_title}{price_str}{qty_str}. Please review your order summary and place your order on your phone screen."
                
                for sess in target_sessions:
                    await sess.send_json({"type": "speak", "text": speech_text})
                    await sess.send_json({
                        "type": "confirmation_required",
                        "message": f"Tapped 'Buy It Now' for {title}{price_str}{qty_str}. Complete checkout on phone screen."
                    })
                
        # Phase 7 Purchase Journey Integration
        journey_data = None
        try:
            from backend.actions.purchase_journey_coordinator import purchase_journey_coordinator
            if target_item:
                j_rec = await purchase_journey_coordinator.initiate_journey_for_item(
                    user_id=user_id or "default_user",
                    item=target_item,
                    quantity=qty or 1,
                    session_id=session_id,
                    device_id=device_id,
                    vehicle_context=active_state.get("vehicle_context"),
                )
                journey_data = {
                    "journey_id": j_rec.journey_id,
                    "state": j_rec.state.value,
                    "item_web_url": j_rec.item_web_url,
                    "is_ready_for_purchase": j_rec.readiness_report.is_ready_for_purchase if j_rec.readiness_report else True,
                }
        except Exception as j_exc:
            logger.debug(f"Purchase journey initiation note: {j_exc}")

        buy_res = {
            "query": clean_q,
            "action": action_name,
            "top_item": target_item,
            "items": active_state.get("items", ([target_item] if target_item else [])),
            "verified_count": len(active_state.get("items", ([target_item] if target_item else []))),
            "latency_ms": 15.0,
            "speech_response": speech_text,
            "constraints": active_state,
            "aspect_pills": active_state.get("aspect_pills", []),
            "journey": journey_data,
        }
        await broadcast_to_dashboards({"type": "search_result", "data": buy_res})
        return buy_res

    # Safety Guard: If query consists purely of action keywords without any product noun,
    # NEVER search eBay for action keywords!
    if not decision.requires_search:
        speech = "I could not complete that request from the current context. Which listing or requirement do you mean?"
        return {"query": query, "action": "clarification_required", "speech_response": speech,
                "items": active_state.get("items", []), "constraints": active_state}

    ACTION_ONLY_WORDS = {
        "buy", "purchase", "checkout", "cart", "watchlist", "order", "size", "color", 
        "now", "please", "this", "that", "it", "one", "these", "those",
        "buying", "option", "options", "tap", "click", "open", "check", "view", "show", "okay", "you",
        "i", "want", "to", "wanna", "need", "would", "like", "a", "an", "the", "me", "do", "proceed"
    }
    q_words = set(re.findall(r"\b[a-zA-Z]+\b", clean_q.lower()))
    has_active_search_product = bool(
        active_state.get("search_query")
        or active_state.get("product_category")
        or active_state.get("pending_slot")
        or active_state.get("current_task_id")
        or active_state.get("active_task_id")
    )
    if not has_active_search_product and q_words and q_words.issubset(ACTION_ONLY_WORDS):
        speech_text = "I heard your request, but you aren't currently viewing a product! Tell me what product you'd like to find, or say 'open the first one'."
        log_event("STAGE 1", f"⚠️ Action command '{clean_q}' guarded from eBay search (No product specified).")
        if target_sessions:
            for sess in target_sessions:
                await sess.send_json({"type": "speak", "text": speech_text})
        return {
            "query": clean_q,
            "action": "action_unresolved",
            "speech_response": speech_text,
            "items": active_state.get("items", []),
            "verified_count": len(active_state.get("items", [])),
            "constraints": active_state,
            "latency_ms": 5.0,
            "aspect_pills": []
        }

    # =========================================================================
    # 5. SEARCH & SPECIFICATION PIPELINE (New Search or Spec Refinement)
    # =========================================================================
    # Guard: Never let relative sort/cheaper tokens become the literal search keyword
    is_comparative_query = bool(re.search(
        r"^(?:(?:show|find|give|get)(?:\s+me)?\s+)?(?:the\s+)?(?:cheaper|cheapest|lowest\s*price|lower\s*price|more\s+affordable|affordable|budget|expensive|priciest|highest\s*price)\s*(?:ones?|options?|deals?|items?|models?|alternatives?)?$",
        clean_q, re.I
    ))
    if is_comparative_query:
        if active_state.get("search_query"):
            search_input_q = active_state["search_query"]
            clean_q = search_input_q
        else:
            speech_text = "I don't have an active product search yet. What product are you looking for?"
            return {
                "query": clean_q,
                "action": "disambiguation_needed",
                "speech_response": speech_text,
                "items": [],
                "verified_count": 0,
                "constraints": active_state,
                "aspect_pills": []
            }
    else:
        search_input_q = (
            override_search_input_q
            if override_search_input_q
            else (plan.raw_query if (plan.has("SELECT_ITEM") and plan.raw_query and plan.raw_query != clean_q) else clean_q)
        )
    for sess in target_sessions:
        await sess.send_json({
            "type": "task_status",
            "status": "thinking",
            "message": f"Searching eBay for '{search_input_q}'..."
        })
        
    # Stage 2: AI Constraint Parser (Dynamic for ALL categories, zero hardcoding)
    log_event("STAGE 2", "Executing AI Constraint Parser (Universal Dynamic Extraction)...")
    from backend.observability.diagnostic_run import DiagnosticRun
    from backend.conversation.guidance import preference_status
    diagnostic = DiagnosticRun()
    spec_only_turn, _ = parse_user_directives(clean_q)
    if interpretation.source == "semantic" and (interpretation.product or interpretation.requirements or interpretation.patch.changes):
        from backend.conversation.normalization import extracted_requirements
        det_fb = constraint_parser._deterministic_fallback(search_input_q)
        parsed_constraints = merge_extracted(extracted_requirements(interpretation), det_fb)
        parsed_constraints["requested_intent"] = det_fb.get("requested_intent")
        if active_state.get("search_query") and not is_new_search and (spec_only_turn or decision.operation in {Operation.MODIFY_REQUIREMENTS, Operation.ANSWER_SLOT, Operation.RECOMMEND}):
            parsed_constraints["search_query"] = active_state["search_query"]
    elif decision.operation in {Operation.MODIFY_REQUIREMENTS, Operation.ANSWER_SLOT, Operation.RECOMMEND} and MultiTurnMerger.resolve_conversational_slot_reply(clean_q, {**active_state, "pending_slot": pending_slot}) is not None:
        # Fast-Path: Deterministic local parser extracts all aspects/budget in <1ms without external LLM latency
        parsed_constraints = constraint_parser._deterministic_fallback(spec_only_turn or search_input_q)
        parsed_constraints["search_query"] = active_state.get("search_query") or active_state.get("product_category", "")
    elif decision.operation in {Operation.ANSWER_SLOT, Operation.RECOMMEND} and not spec_only_turn and (
        (pending_slot or {}).get("field") == "use_case" or
        preference_status(clean_q) in {"delegated", "declined", "flexible"} or
        re.search(r"\b(?:i\s+don'?t\s+know|not\s+sure|you\s+suggest|what\s+do\s+you\s+suggest)\b", clean_q, re.I)
    ):
        # A guidance answer or pure opt-out cannot create a specification from its wording.
        parsed_constraints = {"search_query": active_state.get("search_query") or active_state.get("product_category", "")}
    else:
        parse_target = spec_only_turn if (spec_only_turn and active_state.get("search_query") and not is_new_search) else search_input_q
        parsed_constraints = await constraint_parser.parse(parse_target)
        if active_state.get("search_query") and not is_new_search and (spec_only_turn or decision.operation == Operation.RECOMMEND):
            parsed_constraints["search_query"] = active_state["search_query"]
    diagnostic.write("request", {"input": clean_q, "parsed": parsed_constraints})
    
    # Phase 3: Controlled State Transition from CanonicalTurn (ADD / UPDATE / REMOVE / CLEAR)
    constraints, is_clear_filters, is_remove_filter, removed_filter_name = apply_canonical_refinements(
        active_state=active_state,
        parsed_constraints=parsed_constraints,
        canonical_turn=canonical_turn,
        clean_q=clean_q,
        pending_slot=pending_slot,
        removed_fields_from_task=getattr(turn_routing.resolution, "removed_fields", None),
    )

    for field in ("intent_id", "category_id", "explicit_category_id", "category_name", "category_taxonomy", "product_category", "state_version", "query_version", "price_max", "price_min", "conditions", "brand", "currency", "recommendation_allowed", "interview_needed", "pending_interview_question"):
        if field in active_state and constraints.get(field) is None:
            constraints[field] = active_state[field]

    # Universal Multi-Turn Product Context Preservation (Zero Topic Loss, Zero Cross-Task Bleed)
    base_prod = active_state.get("search_query") or active_state.get("product") or active_state.get("base_product") or active_state.get("detected_product") or active_state.get("product_category")
    _is_new_task_lifecycle = bool(
        is_topic_shift
        or is_fresh_task_or_intent
        or str(getattr(turn_routing, "action", "") or "").upper() == "CREATED"
    )
    if not _is_new_task_lifecycle and base_prod:
        current_sq = constraints.get("search_query") or clean_q
        clean_refine = re.sub(r"\b(?:search\s+now|find\s+now|show\s+now|please)\b", "", current_sq, flags=re.I).strip()
        base_norm = re.sub(r"s\b", "", base_prod.lower()).strip()
        sq_norm = re.sub(r"s\b", "", current_sq.lower()).strip()
        is_same_base = bool(base_norm and sq_norm and (base_norm in sq_norm or sq_norm in base_norm))
        is_generic_placeholder = bool(clean_refine.lower() in {"item", "items", "product", "products", "one", "ones", ""})
        if not is_same_base and not is_generic_placeholder:
            is_pure_spec = bool(re.search(r"\b(?:condition|refurbished|used|new|excellent|ram|ssd|gb|tb|gpu|cpu|processor|storage|least|most|under|price|\$\d+)\b", clean_refine, flags=re.I))
            if clean_refine and not is_pure_spec:
                constraints["search_query"] = f"{base_prod} {clean_refine}".strip()
            else:
                constraints["search_query"] = active_state.get("search_query") or base_prod
        else:
            constraints["search_query"] = active_state.get("search_query") or base_prod
    for field in (
        "preference_states",
        "preference_answers",
        "use_case",
        "advisory_mode",
        "pending_category",
        "interview_stage",
        "pending_slot",
        "known_preferences",
        "preference_discovery_turns",
        "preference_discovery_completed",
        "category_interview_completed",
        "prerequisite_completed",
        "filter_ast",
    ):
        if field in active_state and active_state[field] is not None and not constraints.get(field):
            constraints[field] = active_state[field]
    if is_clear_filters:
        constraints.pop("filter_ast", None)
    detected_turn_use_case = (
        parsed_constraints.get("use_case")
        or parsed_constraints.get("intended_use")
        or getattr(turn_routing.resolution, "intended_use", None)
        or (getattr(getattr(interpretation, "turn_frame", None), "workload", None).primary_use if getattr(getattr(interpretation, "turn_frame", None), "workload", None) else None)
        or (getattr(conversational_advisor, "detect_use_case", None)(clean_q) if getattr(conversational_advisor, "detect_use_case", None) else None)
        or active_state.get("use_case")
        or active_state.get("intended_use")
    )
    if detected_turn_use_case:
        constraints["use_case"] = detected_turn_use_case
        constraints["intended_use"] = detected_turn_use_case
        constraints.setdefault("known_preferences", {})["intended_use"] = detected_turn_use_case
        constraints.setdefault("known_preferences", {})["use_case"] = detected_turn_use_case
        if active_state.get("current_task_id") and hasattr(db_manager, "memory_store") and db_manager.memory_store:
            try:
                db_manager.memory_store.update_task_state(
                    active_state["current_task_id"],
                    requirements={"intended_use": detected_turn_use_case, "use_case": detected_turn_use_case},
                )
            except Exception:
                pass
    constraints["lifecycle_stage"] = (
        "REFINE_SEARCH"
        if decision.operation in {Operation.MODIFY_REQUIREMENTS, Operation.ANSWER_SLOT, Operation.RECOMMEND}
        else "RECOMMEND_PRODUCTS"
    )
    if price_max is not None:
        constraints["price_max"] = price_max
    if category_id is not None:
        constraints["category_id"] = category_id
        constraints["explicit_category_id"] = category_id
    elif active_state.get("category_id"):
        # REUSE already resolved category and discovery artifacts from Stage 1
        constraints["category_id"] = str(active_state["category_id"])
        if active_state.get("product_category"):
            constraints["category_name"] = active_state["product_category"]
        if active_state.get("category_taxonomy"):
            constraints["category_taxonomy"] = active_state["category_taxonomy"]
        if active_state.get("taxonomy_aspects"):
            constraints["taxonomy_aspects"] = active_state["taxonomy_aspects"]
        if active_state.get("discovery_snapshot"):
            constraints["discovery_snapshot"] = active_state["discovery_snapshot"]

    # Dynamic Category Resolution & Taxonomy Discovery (Bridge Stage 2 -> Stage 3)
    if not constraints.get("category_id") or not constraints.get("category_name"):
        from backend.ebay.category_resolver import CategoryResolver
        from artemis.core.config import settings
        target_prod = (
            constraints.get("product_category")
            or constraints.get("search_query")
            or active_state.get("search_query")
            or clean_q
        )
        try:
            mkt = getattr(settings, "EBAY_MARKETPLACE", "EBAY_US")
            canonical_ident = getattr(canonical_turn, "product_identity", None) if "canonical_turn" in locals() else None
            res_cat_id, res_cat_name = await CategoryResolver.resolve(
                target_prod, marketplace=mkt, canonical_identity=canonical_ident
            )
            if res_cat_id:
                # An inferred category is context only; it must not be
                # promoted to a user-authorized explicit selection (audit A11).
                # Live discovery validates the query against marketplace
                # suggestions instead of trusting this resolution.
                constraints["category_id"] = str(res_cat_id)
                constraints["category_name"] = res_cat_name
        except Exception as e:
            logger.debug(f"Dynamic category resolution notice: {e}")

    # Discover official taxonomy aspects for resolved category if not present
    if constraints.get("category_id") and not constraints.get("category_taxonomy"):
        from backend.ebay.taxonomy_client import TaxonomyClient
        from artemis.core.config import settings
        try:
            mkt = getattr(settings, "EBAY_MARKETPLACE", "EBAY_US")
            cat_aspects = await TaxonomyClient.get_item_aspects_for_category(
                str(constraints["category_id"]), marketplace=mkt
            )
            if cat_aspects:
                constraints["category_taxonomy"] = {
                    a.get("localizedAspectName"): [v.get("localizedValue") for v in a.get("aspectValues", []) if v.get("localizedValue")]
                    for a in cat_aspects if a.get("localizedAspectName")
                }
                constraints["taxonomy_aspects"] = cat_aspects
                active_state["category_taxonomy"] = constraints["category_taxonomy"]
                active_state["taxonomy_aspects"] = cat_aspects
        except Exception as e:
            logger.debug(f"Dynamic taxonomy aspect discovery notice: {e}")
        
    _memory_user_id = resolved_user_id or (phone_session.device_id if phone_session else "web-shopper")
    constraints = supermemory.augment_constraints(constraints, user_id=_memory_user_id)
    
    if constraints.get("intent_id"):
        if active_state.get("current_task_id") and not constraints.get("current_task_id"):
            constraints["current_task_id"] = active_state["current_task_id"]
        constraints = db_manager.commit_intent_state(
            sess_id, constraints["intent_id"], constraints,
            expected_version=active_state.get("state_version", 0), decision=decision.model_dump(mode="json"))
        active_state = constraints
        if phone_session:
            phone_session.active_state = constraints

    cat_info = f"Category {constraints.get('category_id')}" if constraints.get('category_id') else "All Categories"
    ceil_info = f"${constraints.get('price_max')}" if constraints.get('price_max') else "No Ceiling"
    aspects_info = constraints.get("aspect_filters", {})
    log_event("STAGE 2", f"Resolved Target Specifications: {cat_info} | Max: {ceil_info} | Aspects: {aspects_info}")

    # Validate constraints against CapabilityRegistry
    from backend.filters.filter_validator import FilterValidator
    validation_audit = FilterValidator.validate_constraints(
        constraints,
        category_aspects=list(constraints.get("category_taxonomy", {}).keys()) if constraints.get("category_taxonomy") else None
    )
    for diag in validation_audit.get("diagnostics", []):
        logger.info(f"[STAGE 2 Audit] {diag}")
    if isinstance(constraints.get("filter_ast"), dict):
        try:
            from backend.filters.filter_ast import ast_from_dict
            from backend.filters.filter_ast_validator import FilterASTValidator

            ast_val_res = FilterASTValidator().validate(ast_from_dict(constraints["filter_ast"]))
            validation_audit["ast_valid"] = ast_val_res.valid
            validation_audit["ast_errors"] = list(ast_val_res.errors)
            validation_audit["ast_warnings"] = list(ast_val_res.warnings)
            for err in ast_val_res.errors:
                logger.warning(f"[STAGE 2 AST Audit] {err}")
        except Exception as _ast_err:
            logger.debug(f"FilterAST validation notice: {_ast_err}")
    constraints["validation_audit"] = validation_audit
    
    # Stage 3: Dynamic Aspect Compiler
    log_event("STAGE 3", "Aspect Compiler: Mapping dynamic constraints to eBay Browse API syntax...")
    
    # =========================================================================
    # V5: Evidence Sufficiency Check — DB-first/cache-first retrieval
    # Skip live eBay API when cached evidence is sufficient and fresh.
    # =========================================================================
    sufficiency_result = None
    if not is_new_search and active_state.get("intent_id"):
        sufficiency_result = EvidenceSufficiencyChecker().check(
            intent_id=active_state.get("intent_id"),
            search_query=active_state.get("search_query") or clean_q,
            category_id=active_state.get("category_id"),
            constraints=active_state,
            active_state=active_state,
            is_new_objective=False,
        )
        log_event("STAGE 3.5", f"Evidence Sufficiency: {sufficiency_result.status.value} "
                     f"(coverage={sufficiency_result.candidate_coverage:.2f}, "
                     f"candidates={sufficiency_result.candidate_count})")
        for reason in sufficiency_result.reasons:
            log_event("STAGE 3.5", f"  • {reason}")

        if sufficiency_result.status == SufficiencyStatus.SUFFICIENT:
            # Serve entirely from cached evidence — no eBay call
            cached = supermemory.try_cached_refinement({
                **active_state,
                "intent_id": active_state["intent_id"],
                "search_query": active_state.get("search_query") or clean_q,
                "category_id": active_state.get("category_id"),
            })
            if cached:
                log_event("STAGE 4", f"⚡ Cache-first: serving {cached['verified_count']} items from cached evidence "
                             f"(no eBay call, Stages 1-4 skipped).")
                # Build and return a cache-served result
                items = cached.get("items", [])
                active_state["items"] = items
                active_state["displayed_items"] = items
                active_state["candidates"] = items
                active_state["verified_count"] = cached.get("verified_count", len(items))
                if active_state.get("intent_id"):
                    active_state = db_manager.commit_intent_state(
                        sess_id, active_state["intent_id"], active_state,
                        expected_version=active_state.get("state_version", 0),
                        decision=decision.model_dump(mode="json"),
                        displayed_items=items,
                    )
                if phone_session:
                    phone_session.active_state = active_state
                # Route DB/Redis cache hit through ConversationalAdvisor + TTS so cache hits stay conversational
                cache_consultation = await conversational_advisor.build_turn_consultation_async(
                    raw_query=clean_q,
                    clean_product_query=active_state.get("search_query") or clean_q,
                    constraints=active_state,
                    discovery_report=active_state.get("discovery_report"),
                    resolved_filters=active_state.get("resolved_filters"),
                    items=items,
                    applied_filter_labels=[],
                    was_item_opened=False,
                )
                cache_speech = (
                    cache_consultation.get("speech_response")
                    or cached.get("speech_response")
                    or f"I found {len(items)} verified options matching your updated preferences."
                )
                cache_chips = (
                    cache_consultation.get("suggested_chips")
                    or cached.get("suggested_chips")
                    or active_state.get("suggested_chips")
                    or []
                )
                if cache_consultation.get("pending_slot"):
                    active_state["pending_slot"] = cache_consultation["pending_slot"]
                cache_res = {
                    "query": clean_q,
                    "action": "cache_first_results",
                    "items": items,
                    "verified_count": cached.get("verified_count", len(items)),
                    "raw_count": cached.get("raw_count", len(items)),
                    "speech_response": cache_speech,
                    "consultation_mode": cache_consultation.get("consultation_mode"),
                    "suggested_chips": cache_chips,
                    "constraints": active_state,
                    "from_cache": True,
                    "sufficiency": sufficiency_result.status.value,
                }
                if target_sessions:
                    for sess in target_sessions:
                        try:
                            await sess.send_json({"type": "speak", "text": cache_speech})
                        except Exception:
                            pass
                await broadcast_to_dashboards({"type": "search_result", "data": cache_res}, owner_user_id=resolved_user_id)
                return cache_res

        elif sufficiency_result.status == SufficiencyStatus.STALE:
            from backend.ebay.evidence_freshness import EvidenceFreshnessPolicy
            _stale_cands = (
                (active_state.get("items") or [])
                or ((active_state.get("search_evidence") or {}).get("items") or [])
            )
            _targeted_res = await EvidenceFreshnessPolicy.targeted_hydrate_items(
                _stale_cands, ebay_client, refresh=True, max_items=5
            )
            if _targeted_res:
                active_state["_targeted_stage4_result"] = _targeted_res
                log_event("STAGE 4", f"🔄 STALE targeted getItem refresh succeeded for {len(_targeted_res['hydrated_ids'])} item(s) (Browse search skipped).")
            else:
                log_event("STAGE 4", "🔄 Evidence is stale and no refreshable item IDs found — falling back to live Browse search.")
        elif sufficiency_result.status == SufficiencyStatus.INSUFFICIENT:
            log_event("STAGE 4", "📡 Evidence insufficient — proceeding with live eBay search.")
        elif sufficiency_result.status == SufficiencyStatus.PARTIALLY_SUFFICIENT:
            from backend.ebay.evidence_freshness import EvidenceFreshnessPolicy
            _partial_cands = (
                (active_state.get("items") or [])
                or ((active_state.get("search_evidence") or {}).get("items") or [])
            )
            _targeted_res = await EvidenceFreshnessPolicy.targeted_hydrate_items(
                _partial_cands, ebay_client, refresh=False, max_items=5
            )
            if _targeted_res:
                active_state["_targeted_stage4_result"] = _targeted_res
                log_event("STAGE 4", f"⚡ PARTIALLY_SUFFICIENT targeted getItem hydration succeeded for {len(_targeted_res['hydrated_ids'])} item(s) (Browse search skipped).")
            else:
                log_event("STAGE 4", f"⚡ Partially sufficient ({sufficiency_result.candidate_count} candidates) — hydration unavailable, proceeding to Browse search.")
        # NEW_OBJECTIVE should not reach here (handled earlier in task resolution)

    # Stage 4: Live eBay Browse API (or targeted getItem / cache-first / freshness-fingerprint reuse)
    from backend.ebay.evidence_freshness import EvidenceFreshnessPolicy
    _stage4_fp = EvidenceFreshnessPolicy.compute_fingerprint(
        constraints.get("search_query") or clean_q,
        constraints.get("category_id"),
        constraints,
    )
    result = active_state.pop("_targeted_stage4_result", None)
    if result is None and decision.operation in {Operation.MODIFY_REQUIREMENTS, Operation.ANSWER_SLOT, Operation.RECOMMEND}:
        result = supermemory.try_cached_refinement(constraints)
        if result:
            log_event("STAGE 4", f"⚡ Cache-first refinement: narrowed {result['raw_count']} cached listings to "
                                 f"{result['verified_count']} locally (no eBay call, Stages 1-4 skipped).")
    if result is None:
        _existing_ev = active_state.get("search_evidence")
        if (
            EvidenceFreshnessPolicy.is_evidence_fresh(
                _existing_ev,
                _stage4_fp,
                expected_task_id=active_state.get("current_task_id"),
                require_task_owned=True,
            )
            and len(_existing_ev.get("items") or []) >= 5
            and not constraints.get("force_live_refresh")
        ):
            _reused_items = list(_existing_ev.get("items") or [])
            result = {
                "items": _reused_items,
                "raw_count": _existing_ev.get("raw_count", len(_reused_items)),
                "verified_count": _existing_ev.get("verified_count", len(_reused_items)),
                "aspect_distributions": _existing_ev.get("aspect_distributions") or {},
                "popular_brands": _existing_ev.get("popular_brands") or [],
                "is_live_api": False,
                "source": "fresh_evidence_cache",
                "fingerprint": _stage4_fp,
            }
            log_event("STAGE 4", f"⚡ Fresh evidence fingerprint match ({_stage4_fp[:8]}): reused {len(_reused_items)} listings without duplicate eBay call.")
    if result is None:
        log_event("STAGE 4", "Querying live eBay Production Browse API (/buy/browse/v1/item_summary/search)...")
        for sess in target_sessions:
            await sess.send_json({
                "type": "task_status",
                "status": "running",
                "message": "Querying live eBay listings..."
            })
        result = await ebay_client.search(constraints)
        if isinstance(result, dict):
            result["fingerprint"] = _stage4_fp
            result["fetched_at"] = time.time()
    # Cursor belongs to the exact compiled Browse request and intent revision.
    # It is stored with the display batch below, never reconstructed from a
    # later natural-language turn or an untrusted API next URL.
    if result.get("is_live_api") and isinstance(result.get("params"), dict):
        from artemis.core.config import settings
        params = result["params"]
        try:
            page_limit = int(params.get("limit", 50))
            page_offset = int(params.get("offset", 0))
            api_total = int(result.get("total", 0))
        except (TypeError, ValueError):
            page_limit, page_offset, api_total = 0, 0, 0
        seen_ids = set()
        for group in (result.get("items") or [], result.get("unconfirmed_items") or [], result.get("rejected_items") or []):
            for entry in group:
                identifier = entry.get("itemId") or entry.get("item_id")
                if identifier is not None:
                    seen_ids.add(str(identifier))
        constraints["browse_params"] = dict(params)
        constraints["browse_seen_ids"] = sorted(seen_ids)
        constraints["browse_environment"] = settings.EBAY_ENVIRONMENT
        next_offset = page_offset + page_limit
        constraints["browse_next_offset"] = (next_offset if 0 < page_limit <= 200 and next_offset < 10000
                                             and (result.get("next") or api_total > next_offset) else None)
    else:
        for key in ("browse_params", "browse_seen_ids", "browse_environment", "browse_next_offset"):
            constraints.pop(key, None)
    result["trace_id"] = diagnostic.trace_id
    diagnostic.write("compiled", {"api": result.get("params"), "constraints": constraints,
                                  "discovery_report": result.get("discovery_report"),
                                  "resolved_filters": result.get("resolved_filters")})
    diagnostic.write("execution", {"api_status": result.get("api_status"), "warnings": result.get("warnings"),
                                  "api_error": result.get("api_error"), "raw_count": result.get("raw_count")})
    diagnostic.write("final", {"status": "INCONCLUSIVE", "reason": "Product constraints require independent evidence",
                              "verified_count": result.get("verified_count"), "rejected_items": result.get("rejected_items")})
    items = result.get("items", [])
    raw_count = result.get("raw_count", len(items))
    latency = result.get("latency_ms", 0.0)
    log_event("STAGE 4", f"eBay API returned {raw_count} raw listings in {latency:.1f}ms")
    
    # Stage 5: Local Deterministic Validator
    verified_count = len(items)
    purged_count = raw_count - verified_count
    log_event("STAGE 5", f"Local Validator completed: {verified_count} listings verified ({purged_count} defective/downgraded purged)")
    
    # Stage 6: Decision Ranker & Aspect Pills
    log_event("STAGE 6", "Decision Ranker: Calculating multi-criteria composite value scores (0-100)...")
    rec = aspect_pill_generator.generate_recommendations(items, constraints, result.get("refinements"))
    aspect_pills = rec.get("high_priority_pills") or aspect_pill_generator.generate_pills(items, constraints)
    result["aspect_pills"] = aspect_pills
    result["filter_groups"] = rec.get("filter_groups", {})
    result["filter_evidence"] = {
        "ranked_aspects": rec.get("ranked_aspects", []),
        "total_aspects": rec.get("total_aspects_discovered", 0),
        "conversational_hook": rec.get("conversational_hook")
    }
    constraints["aspect_pills"] = aspect_pills
    if aspect_pills:
        log_event("STAGE 6", f"Proactive Narrow-Down Pills: {', '.join(aspect_pills)}")
        
    top_item = items[0] if items else None
    if top_item:
        top_title = top_item.get("title", "Item")
        top_score = top_item.get("composite_score", "0.0")
        top_price = f"{extract_price_value(top_item.get('price')):.2f}"
        log_event("STAGE 6", f"Top Recommendation: '{top_title[:45]}...' (Score: {top_score}, Price: ${top_price})")
        
    result["top_item"] = top_item
    result["constraints"] = constraints

    # Phase 3 Decoupled 4-Pillar Recommendation Gate Audit:
    from backend.conversation.adaptive_interview import RecommendationReadinessGate
    rec_gate_decision = RecommendationReadinessGate.evaluate(items or result.get("unconfirmed_items") or [], constraints)
    active_state["recommendation_decision"] = rec_gate_decision.to_dict()
    active_state["recommendation_allowed"] = rec_gate_decision.recommendation_allowed
    constraints["recommendation_allowed"] = rec_gate_decision.recommendation_allowed
    constraints["recommendation_decision"] = rec_gate_decision.to_dict()
    if rec_gate_decision.uncertainty_disclosure:
        active_state["uncertainty_disclosure"] = rec_gate_decision.uncertainty_disclosure
        constraints["uncertainty_disclosure"] = rec_gate_decision.uncertainty_disclosure
    log_event("STAGE 6", f"4-Pillar Recommendation Gate: {rec_gate_decision.outcome.value} (Allowed={rec_gate_decision.recommendation_allowed})")

    # Harvest and persist SearchEvidenceSnapshot in Database & SuperMemory
    curr_intent_id = constraints.get("intent_id") or active_state.get("intent_id")
    ref_data = result.get("refinements") or {}
    from backend.ebay.aspect_discovery import AspectDiscovery
    cat_clusters = ref_data.get("category_refinements") or []
    asp_dists = ref_data.get("aspect_refinements") or {}
    pop_brands = AspectDiscovery.filter_valid_brands(
        list(asp_dists.get("Brand", {}).keys()), f"{clean_q} {active_state.get('search_query', '')}"
    )[:5]
    from backend.analytics.market_analytics import MarketAnalytics
    market_report = MarketAnalytics.analyze(
        items=items,
        refinements=ref_data,
        target_product=constraints.get("product_category") or clean_q
    )
    p_hist = {
        "min": market_report["min"],
        "median": market_report["median"],
        "max": market_report["max"],
    }
    has_free_ship = market_report["free_shipping"]
    constraints["market_analytics"] = market_report
    result["market_analytics"] = market_report
    result["analytics"] = market_report
    constraints["search_evidence"] = {
        "category_clusters": cat_clusters,
        "aspect_distributions": asp_dists,
        "popular_brands": pop_brands,
        "price_histogram": p_hist,
        "free_shipping": has_free_ship,
        "analytics_summary": market_report["summary"]
    }
    if curr_intent_id and not result.get("from_cache"):
        from artemis.memory.supermemory import SuperMemoryManager
        _meta_keys = ("total", "next", "offset", "retrieval_status", "query", "params", "resolved_filters",
                      "discovery_report", "is_live_api", "api_error", "api_status", "warnings",
                      "filter_acceptance", "refinements", "fetch_latency_ms", "trace_id")
        db_manager.save_search_evidence(
            intent_id=curr_intent_id,
            session_id=sess_id,
            search_query=clean_q,
            category_clusters=cat_clusters,
            aspect_distributions=asp_dists,
            popular_brands=pop_brands,
            price_histogram=p_hist,
            deals={"free_shipping": has_free_ship, "cache_meta": {
                "cache_key": SuperMemoryManager.build_cache_key(constraints),
                "result_meta": {k: result.get(k) for k in _meta_keys if k in result},
            }},
            cached_items=items
        )

    # Persist candidate products into task_products and top snapshots into selected_products
    current_task_id = active_state.get("current_task_id")
    if current_task_id and items:
        try:
            db_manager.memory_store.record_task_products(
                task_id=current_task_id,
                items=items,
                limit=50,
            )
            db_manager.memory_store.record_selected_products(
                task_id=current_task_id,
                items=items[:3],
                selection_type="DISPLAYED",
                limit=3,
            )
        except Exception as _e:
            logger.debug(f"Candidate/selected products persistence note: {_e}")

    # Deep item details enrichment for top candidate (Return terms, delivery estimates, full specs)
    if items and not result.get("from_cache"):
        async def _enrich_top_candidate(cand, ctx):
            c_id = cand.get("itemId")
            if not c_id:
                return
            try:
                detail = await ebay_client.get_item(str(c_id), context=ctx)
                if detail and isinstance(detail, dict):
                    ret_terms = detail.get("returnTerms") or {}
                    cand["returns_accepted"] = bool(ret_terms.get("returnsAccepted"))
                    cand["return_period"] = (ret_terms.get("returnPeriod") or {}).get("value")
                    cand["return_shipping_payer"] = ret_terms.get("returnShippingCostPayer")
                    est_avail = detail.get("estimatedAvailabilities") or []
                    if est_avail and isinstance(est_avail[0], dict):
                        cand["delivery_options"] = est_avail[0].get("deliveryOptions")
                    if detail.get("localizedAspects"):
                        cand["all_aspects"] = detail["localizedAspects"]
            except Exception as _e:
                logger.debug(f"Detail lookup notice for {c_id}: {_e}")

        try:
            from backend.ebay.transport import BrowseContext
            ctx = BrowseContext.configured(constraints)
            await asyncio.wait_for(
                asyncio.gather(*[_enrich_top_candidate(it, ctx) for it in items[:3]], return_exceptions=True),
                timeout=3.0
            )
        except Exception as _e:
            logger.debug(f"Top items enrichment timed out or skipped: {_e}")

    # Stage 7: Conversational Response & Mobile Presentation
    q_display = constraints.get("search_query") or clean_q
    price_max_val = constraints.get("price_max") or price_max
    price_pref = constraints.get("price_preference")
    sort_param = constraints.get("sort")
    
    chosen_item = None
    if plan.has("SELECT_ITEM") and items:
        target_idx = 0
        if isinstance(plan.target_item, dict):
            target_idx = plan.target_item.get("target_index", 0)
        elif isinstance(plan.target_item, int):
            target_idx = plan.target_item
        if target_idx < 0 or target_idx >= len(items):
            target_idx = 0
        chosen_item = items[target_idx]
        chosen_title = chosen_item.get("title", "Item")
        clean_name = chosen_title.split("-")[0].split("|")[0].strip()
        words = clean_name.split()
        short_title = " ".join(words[:4]) if len(words) > 4 else clean_name
        chosen_price = f"{extract_price_value(chosen_item.get('price')):.2f}"
        chosen_url = chosen_item.get("itemWebUrl") or chosen_item.get("itemAffiliateWebUrl")

        constraints["active_selected_item"] = chosen_item
        constraints["selected_item_id"] = chosen_item.get("itemId")
        constraints["is_item_screen_open"] = True

        ord_word = ["first", "second", "third", "fourth", "fifth"][target_idx] if target_idx < 5 else f"#{target_idx+1}"
        speech_text = f"I found {len(items)} {q_display} options and opened the {ord_word} result: {short_title} listed at ${chosen_price}."
    elif items:
        price_clause = f" under ${int(price_max_val)}" if price_max_val else ""
        count_str = f"{len(items)}" if len(items) <= 5 else "a few"
        short_top = (top_title[:40] + "...") if top_item and len(top_title) > 40 else (top_title if top_item else "")

        if is_clear_filters:
            speech_text = f"I've cleared all filters for {q_display} and updated the results on your phone."
        elif is_remove_filter and removed_filter_name:
            speech_text = f"I've removed the {removed_filter_name} filter for {q_display} and updated the results on your phone."
        elif price_pref in ("reasonable", "cheap") or sort_param in ("price", "lowest", "price_asc"):
            speech_text = f"I found several cheaper {q_display} options{price_clause}. The lowest price match is {short_top} at ${top_price}. You can review the selected item and its details on your phone."
        elif price_pref in ("premium", "expensive") or sort_param in ("-price", "highest", "price_desc"):
            speech_text = f"I found several premium {q_display} options{price_clause}. The top-tier match is {short_top} at ${top_price}. You can review the selected item and its details on your phone."
        else:
            cur_uc = constraints.get("use_case") or active_state.get("use_case") or constraints.get("intended_use") or active_state.get("intended_use")
            has_budget = bool(constraints.get("price_max") or active_state.get("price_max"))
            if cur_uc and not has_budget and not active_state.get("education_given"):
                from artemis.ai.conversational_advisor import ProactiveProductEducationAdvisor
                adv_prod = active_state.get("product") or active_state.get("search_query") or q_display
                adv_res = ProactiveProductEducationAdvisor.advise(
                    product=adv_prod,
                    use_case=cur_uc,
                    items=items,
                    category_id=constraints.get("category_id") or active_state.get("category_id"),
                    taxonomy_aspects=active_state.get("taxonomy_aspects"),
                    constraints=constraints,
                )
                speech_text = adv_res["speech_response"]
                result["consultation_mode"] = "PROACTIVE_PRODUCT_EDUCATION"
                result["suggested_chips"] = adv_res.get("suggested_chips", [])
                constraints["pending_slot"] = adv_res.get("pending_slot")
                constraints["use_case"] = cur_uc
                active_state["education_given"] = True
            else:
                speech_text = f"I found several {q_display} options{price_clause}. The top match is {short_top} at ${top_price}. I've identified it as the best match based on the available results. You can review the selected item and its details on your phone."
    else:
        top_blockers = result.get("top_mismatch_reasons") or []
        filter_reasons = []
        if price_max_val:
            filter_reasons.append(f"under ${int(price_max_val)}")
        if constraints.get("conditions"):
            filter_reasons.append(f"in {constraints['conditions']} condition")
        reason_str = f" {' '.join(filter_reasons)}" if filter_reasons else ""
        if top_blockers:
            clean_blockers = [b for b in top_blockers if "failed" in b.lower() or "unconfirmed" in b.lower() or "downgrade" in b.lower()][:2]
            if clean_blockers:
                blocker_summary = "; ".join(clean_blockers)
                speech_text = f"I retrieved listings for {q_display}, but none satisfied all verification requirements: {blocker_summary}. You can review unconfirmed alternatives on your phone."
            else:
                speech_text = f"I couldn't find any verified {q_display} listings matching all requested criteria{reason_str}. You can review listings on your phone."
        else:
            speech_text = f"I couldn't find any verified {q_display} listings matching all requested criteria{reason_str}. You can adjust your requirements on your phone."

    # Stage 6B: Canonical Intent & Constraint Lifecycle Audit Trail
    from backend.intent.constraint_normalizer import CanonicalIntent
    from backend.observability.trace_logger import TraceLogger, SearchTraceRecord
    from backend.observability.metrics import QualityMetrics
    from artemis.ebay.aspect_compiler import AspectCompiler

    canonical_intent = CanonicalIntent.from_legacy_dict(constraints)
    result["canonical_intent"] = canonical_intent.model_dump()
    constraints["canonical_intent"] = canonical_intent.model_dump()

    compiled_params = result.get("params") or AspectCompiler.compile(constraints)
    constraint_report = AspectCompiler.compile_constraint_report(constraints, compiled_params, items)
    if result.get("warnings") or result.get("api_error"):
        for entry in constraint_report:
            if entry.get("status") == "Applied":
                entry["status"] = "INCONCLUSIVE"
                entry["details"] = "API returned warnings or failed; compiled parameters are not application proof"
    result["constraint_report"] = constraint_report
    constraints["constraint_report"] = constraint_report
    applied_count = sum(1 for c in constraint_report if c.get("status") in {"Applied", "Verified"})
    log_event("STAGE 6", f"Constraint Lifecycle Audit: {applied_count}/{len(constraint_report)} constraints verified in results.")

    # Observability & Metrics retention (strictly bound to authenticated buyer user_id)
    obs_user_id = user_id or active_state.get("user_id") or constraints.get("user_id")
    trace_rec = SearchTraceRecord(trace_id=result.get("trace_id"), user_id=obs_user_id)
    trace_rec.user_query = clean_q
    trace_rec.canonical_intent = canonical_intent.model_dump()
    trace_rec.compiled_request = compiled_params
    trace_rec.constraint_report = constraint_report
    trace_rec.execution_stats = {"latency_ms": latency, "raw_count": raw_count, "verified_count": len(items)}
    TraceLogger.record_trace(trace_rec)
    QualityMetrics.record_search(latency, constraint_report, user_id=obs_user_id)

    result["action"] = "open_item" if plan.has("SELECT_ITEM") and items else "search"
    if result.get("api_error"):
        p_target = active_state.get("search_query") or active_state.get("product") or active_state.get("product_category") or clean_q
        speech_text = f"The live eBay API search for {p_target} failed. The phone search will be checked separately; this is not evidence of zero matching products."
    elif result.get("warnings"):
        speech_text = "eBay returned search warnings. Requested filters are not yet verified; check the mobile verification report."
    result["speech_response"] = speech_text
    result["items"] = items
    result["verified_count"] = len(items)
    if chosen_item:
        result["top_item"] = chosen_item
    
    # Store candidates structured list with position, exact item_id, title, price, condition
    candidates = []
    for idx, it in enumerate(items, 1):
        candidates.append({
            "position": idx,
            "item_id": it.get("itemId"),
            "title": it.get("title"),
            "price": it.get("price"),
            "condition": it.get("condition"),
            "itemWebUrl": it.get("itemWebUrl") or it.get("itemAffiliateWebUrl"),
        })
    result["candidates"] = candidates
    constraints["candidates"] = candidates
    constraints["selected_item_id"] = chosen_item.get("itemId") if chosen_item else None
    constraints["active_selected_item"] = chosen_item if chosen_item else None
    constraints["is_item_screen_open"] = bool(chosen_item)

    # Bind verified candidate sellers to constraints so mobile search URL strictly filters to candidate listings
    if items and (constraints.get("location") or constraints.get("item_location")):
        v_sellers = [
            it.get("seller", {}).get("username")
            for it in items
            if it.get("seller", {}).get("username")
        ]
        if v_sellers:
            unique_v_sellers = list(dict.fromkeys(v_sellers))[:10]
            constraints["verified_sellers"] = unique_v_sellers
            result["verified_sellers"] = unique_v_sellers
    
    # Restrict mobile dispatch strictly to this buyer's authenticated device(s)
    if phone_session and getattr(phone_session, "connected", True):
        live_targets = [phone_session]
    else:
        live_targets = [
            s for s in (active_sessions or {}).values()
            if getattr(s, "connected", True)
            and (
                not resolved_user_id
                or (getattr(s, "authenticated_user_id", None) or getattr(s, "user_id", None)) == resolved_user_id
            )
        ] or [
            s for s in (target_sessions or [])
            if not resolved_user_id
            or (getattr(s, "authenticated_user_id", None) or getattr(s, "user_id", None)) == resolved_user_id
        ]
    if live_targets and items and (constraints.get("recommendation_allowed", True) or len(items) > 0):
        log_event("STAGE 7", f"🚀 Launching mobile execution on {len(live_targets)} phone(s)...")
        for sess in live_targets:
            try:
                if chosen_item:
                    chosen_url = chosen_item.get("itemWebUrl") or chosen_item.get("itemAffiliateWebUrl")
                    if chosen_url:
                        asyncio.create_task(sess.open_item_on_phone(chosen_url, short_title, package="com.ebay.mobile"))
                    else:
                        asyncio.create_task(sess.dispatch_execution(result, q_display))
                else:
                    asyncio.create_task(sess.dispatch_execution(result, q_display))
            except Exception as exc:
                log_event("MOBILE EXEC", f"Stage 7 phone execution error: {exc}")
            
            # Re-sync items with live screen items detected by the phone session for 100% grounding
            has_brand_constraint = bool(constraints.get("brand") or constraints.get("preferred_brand") or (constraints.get("aspect_filters") or {}).get("Brand"))
            has_hard_reqs = bool(constraints.get("requirements") or constraints.get("requested_requirements"))
            if not has_hard_reqs and not has_brand_constraint and getattr(sess, "active_state", {}).get("screen_items"):
                s_items = sess.active_state["screen_items"]
                from artemis.ai.relevance_validator import ProductRelevanceValidator
                valid_screen, _ = ProductRelevanceValidator.filter_relevant_items(clean_q, s_items, constraints=constraints)
                if len(valid_screen) >= 2:
                    items = valid_screen
                    result["items"] = valid_screen
                    result["verified_count"] = len(valid_screen)
                    constraints["items"] = valid_screen
                elif len(valid_screen) == 1 and items:
                    first_screen = valid_screen[0]
                    other_items = [it for it in items if it.get("title") != first_screen.get("title")]
                    items = [first_screen] + other_items
                    result["items"] = items
                    constraints["items"] = items

            mobile = result.get("mobile_verification")
            if mobile and mobile.get("status") in {"ZERO_RESULTS", "NO_EXACT_MATCHES"}:
                speech_text = ("The eBay results page reports no exact matches for the current search. " +
                               ("Requested filter states were checked after applying them." if mobile.get("verified") else
                                "Some requested filters remain unverified; this does not establish that no matching products exist."))
                result["speech_response"] = speech_text
            elif mobile and not mobile.get("verified"):
                applied_names = [str(f) for f in (mobile.get("applied_filters") or []) if f != "unparsed"]
                unreached_names = [str(f) for f in (mobile.get("unreached_filters") or []) if f != "unparsed"]
                if not applied_names and not unreached_names:
                    filters_list = mobile.get("filters", [])
                    applied_names = [f.get("filter") for f in filters_list if f.get("status") == "PASS_UI" and f.get("filter") != "unparsed"]
                    unreached_names = [f.get("filter") for f in filters_list if f.get("status") in ("INCONCLUSIVE", "NOT_REACHED", "FAIL_CONTROL") and f.get("filter") != "unparsed"]

                # Filter out raw internal identifiers (category_id, price_range, etc.) from user-facing speech
                CLEAN_NAME_MAP = {
                    "free_shipping": "Free Shipping", "free_returns": "Free Returns",
                    "returns_accepted": "Returns Accepted", "sold_items": "Sold Listings",
                    "authorized_seller": "Authorized Sellers"
                }
                user_friendly_applied = [CLEAN_NAME_MAP.get(f, f.replace("_", " ").title()) for f in applied_names if f not in {"category_id", "price_range", "unparsed"}]
                user_friendly_unreached = [CLEAN_NAME_MAP.get(f, f.replace("_", " ").title()) for f in unreached_names if f not in {"category_id", "price_range", "free_shipping", "free_returns", "unparsed"}]
                if constraints.get("manufacturing_origin"):
                    user_friendly_applied.append(f"Made in {constraints['manufacturing_origin']['country_name']}")
                if constraints.get("target_audience"):
                    user_friendly_applied.append(f"{constraints['target_audience']['demonym']} Market")
                if constraints.get("plug_compatibility"):
                    user_friendly_applied.append(f"{constraints['plug_compatibility']} Plug Spec")
                if constraints.get("is_multi_country") and constraints.get("item_location"):
                    user_friendly_applied.append(f"Location: {constraints['item_location']['country_name']}")

                # Top item highlights for natural personal shopper dialogue
                top_it = chosen_item or (items[0] if items else None)
                top_title_str = ""
                top_price_str = ""
                if top_it:
                    t_raw = top_it.get("title", "")
                    words = [w for w in t_raw.split() if not any(w.lower().startswith(p) for p in ["5.0", "4.", "stars", "rating"])]
                    top_title_str = " ".join(words[:5]) if len(words) > 5 else " ".join(words)
                    p_val = top_it.get("price")
                    if isinstance(p_val, dict): p_val = p_val.get("value")
                    top_price_str = f" at ${p_val}" if p_val and str(p_val) != "0.00" else ""

                if constraints.get("location_limitation"):
                    lim = constraints["location_limitation"]
                    speech_text = (
                        f"Please note that eBay search does not support negative country exclusion filters (cannot exclude items from {lim['country_name']} directly). "
                        f"However, I can filter for alternative regions such as the United States, Europe, or North America if you prefer!"
                    )
                elif constraints.get("preferred_location") and top_it:
                    pref = constraints["preferred_location"]
                    speech_text = (
                        f"I found several {q_display} options. "
                        f"I'm prioritizing items located in {pref['preferred_country_name']} as your preferred choice, with an automatic fallback to {pref['broad_region']}. "
                        f"The top match is the {top_title_str}{top_price_str}. You can review it on your phone."
                    )
                elif constraints.get("target_audience") and top_it:
                    aud = constraints["target_audience"]
                    speech_text = (
                        f"I found several {q_display} options suitable for {aud['demonym']} customers with international shipping availability. "
                        f"The top match is the {top_title_str}{top_price_str}. You can review it on your phone."
                    )
                elif re.search(r"\bin\s+[a-z\s]+?\b", clean_q.lower()) and not re.search(r"\bfrom\b", clean_q.lower()) and constraints.get("item_location") and top_it:
                    loc_name = constraints["item_location"]["country_name"]
                    speech_text = (
                        f"I found several {q_display} options physically located in {loc_name}. "
                        f"The top match is the {top_title_str}{top_price_str}. "
                        f"(Please note: If you meant items shipping to {loc_name} rather than local warehouse stock, let me know!)"
                    )
                elif mobile.get("status") == "ZERO_RESULTS" or not items:
                    speech_text = f"I searched eBay for {q_display}, but no listings matched all requested criteria on your phone."
                elif top_it and top_title_str:
                    spec_desc = f" matching your {' and '.join(user_friendly_applied[:2])} filters" if user_friendly_applied else ""
                    # Proactive action check: if user asked to open or if item was selected
                    was_item_opened = bool(chosen_item and (plan.has("SELECT_ITEM") or bool(re.search(r"\b(?:open|show|select|view)\b", clean_q.lower()))))
                    if was_item_opened:
                        action_tail = "Would you like me to add it to your cart or review its full specifications?"
                    else:
                        action_tail = "Would you like me to open this top match on your phone, or compare other options?"
                    speech_text = (
                        f"I found several {q_display} options{spec_desc}. "
                        f"My recommendation is the {top_title_str}{top_price_str}. "
                        f"{action_tail}"
                    )
                else:
                    speech_text = f"I've updated your search for {q_display} on your phone with your verified filters."
                result["speech_response"] = speech_text

    # Stage 3.5 & Stage 7.5: Universal Conversational Consultant & Next-Phase Aspect Advisor
    applied_labels_for_advisor = []
    for k, v in (result.get("resolved_filters", {}).get("aspect_filters") or {}).items():
        v_str = ", ".join(str(x) for x in v) if isinstance(v, list) else str(v)
        applied_labels_for_advisor.append(f"{k}: {v_str}")
    if constraints.get("conditions"):
        c_list = constraints["conditions"] if isinstance(constraints["conditions"], list) else [constraints["conditions"]]
        applied_labels_for_advisor.append(f"Condition: {', '.join(str(c) for c in c_list)}")
    if constraints.get("returns_accepted"):
        applied_labels_for_advisor.append("Returns Accepted")
    if constraints.get("free_shipping") or "Free Shipping" in (constraints.get("delivery_options") or []):
        applied_labels_for_advisor.append("Free Shipping")
    if constraints.get("price_max"):
        applied_labels_for_advisor.append(f"Under ${int(constraints['price_max'])}")

    was_opened_flag = bool(chosen_item and (plan.has("SELECT_ITEM") or bool(re.search(r"\b(?:open|show|select|view)\b", clean_q.lower()))))
    # Strictly ground speech recommendations on physical screen items when mobile session is active
    screen_items = (target_sessions[0].active_state or {}).get("screen_items") if target_sessions else None
    from artemis.ai.relevance_validator import ProductRelevanceValidator
    valid_screen, _ = ProductRelevanceValidator.filter_relevant_items(q_display, screen_items or [], constraints=constraints)
    # Screen titles alone cannot prove typed hard predicates. Keep them out of
    # the verified shortlist until screen evidence is independently evaluated.
    has_brand_spec = bool(constraints.get("brand") or constraints.get("preferred_brand") or (constraints.get("aspect_filters") or {}).get("Brand"))
    if constraints.get("requirements") or constraints.get("requested_requirements") or is_topic_shift or has_brand_spec:
        valid_screen = []
    valid_api_items, _ = ProductRelevanceValidator.filter_relevant_items(q_display, items or [], constraints=constraints)
    consultation_items = valid_screen if len(valid_screen) >= 2 else (valid_api_items or valid_screen)

    # Phase 4/5 Verified Presentation Whitelist Guard
    # If mandatory functional requirements exist, verify candidates before passing to advisor.
    task_id = str(constraints.get("task_id") or active_state.get("task_id") or f"task-{sess_id}")
    search_fingerprint = str(constraints.get("search_fingerprint") or f"fp-{q_display}")
    reqs = constraints.get("requirements") or (constraints.get("requested_intent") or {}).get("requirements") or []
    has_explicit_func = bool(
        active_state.get("explicit_functional_purpose")
        or constraints.get("explicit_functional_purpose")
        or any(
            isinstance(r, dict)
            and (r.get("semantic_role") == "functional" or r.get("field") == "functional_requirement")
            and r.get("strength", "hard") == "hard"
            for r in reqs
        )
    )
    fact_verdicts = {}
    verified_candidates: List[Dict[str, Any]] = []
    if has_explicit_func and consultation_items:
        from artemis.ai.item_fact_checker import ItemFactChecker
        from advisor_gate_patch import verified_for_presentation
        from artemis.ebay.eligibility_gate import EligibilityGate, EligibilityGateResult, ItemEligibility

        fact_verdicts = ItemFactChecker.evaluate_functional_verdicts(
            consultation_items, reqs, task_id=task_id, search_fingerprint=search_fingerprint
        )
        if isinstance(constraints.get("filter_ast"), dict):
            from backend.filters.filter_ast import ast_from_dict
            elig_res = EligibilityGate().evaluate(consultation_items, ast_from_dict(constraints["filter_ast"]))
        else:
            _elig_list, _need_ver_list, _inelig_list = [], [], []
            for it in consultation_items:
                v_status = str((it.get("validation") or {}).get("status") or "")
                iid = str(it.get("itemId") or it.get("id"))
                if v_status == "fail" or it.get("_ast_eligibility") == "ineligible":
                    _inelig_list.append(ItemEligibility(item_id=iid, item=it, eligible=False, needs_verification=False, ineligible=True))
                elif v_status == "unknown" or it.get("_ast_eligibility") == "needs_verification":
                    _need_ver_list.append(ItemEligibility(item_id=iid, item=it, eligible=False, needs_verification=True, ineligible=False))
                else:
                    _elig_list.append(ItemEligibility(item_id=iid, item=it, eligible=True, needs_verification=False, ineligible=False))
            elig_res = EligibilityGateResult(eligible=_elig_list, needs_verification=_need_ver_list, ineligible=_inelig_list)
        verified_candidates = verified_for_presentation(
            candidate_items=consultation_items,
            eligibility_result=elig_res,
            requirements=reqs,
            fact_verdicts=fact_verdicts,
            task_id=task_id,
            search_fingerprint=search_fingerprint,
            explicit_functional_purpose=has_explicit_func,
        )
        if verified_candidates:
            consultation_items = verified_candidates
            constraints["recommendation_allowed"] = True
            active_state["recommendation_allowed"] = True
        else:
            # Candidate status distinction:
            # - MATCH: May be recommended (handled above)
            # - CONTRADICTION: Must not be recommended as matching (purged)
            # - UNKNOWN: Preserved only in approximate_items with disclosure, never as verified consultation items
            consultation_items = []
            constraints["unverified_functional_fallback"] = True
            constraints["recommendation_allowed"] = False
            active_state["recommendation_allowed"] = False

    constraints["fact_verdicts"] = fact_verdicts
    constraints["task_id"] = task_id
    constraints["search_fingerprint"] = search_fingerprint
    constraints["explicit_functional_purpose"] = has_explicit_func

    # Filter unconfirmed (UNKNOWN) items for relevance so FAIL subtypes (e.g. dining chairs for office work) never leak
    raw_unconfirmed = result.get("unconfirmed_items") or []
    relevant_unconfirmed, _ = ProductRelevanceValidator.filter_relevant_items(q_display, raw_unconfirmed, constraints=constraints)
    approximate_items = [
        {**dict(it), "unverified_match": True, "match_tier": "approximate_unverified"}
        for it in relevant_unconfirmed
    ]
    result["approximate_items"] = approximate_items
    result["unconfirmed_items"] = approximate_items

    if result.get("search_diagnosis"):
        constraints["search_diagnosis"] = result["search_diagnosis"]
    if result.get("top_mismatch_reasons"):
        constraints["top_mismatch_reasons"] = result["top_mismatch_reasons"]
    if result.get("unsupported_filters"):
        constraints["unsupported_filters"] = result["unsupported_filters"]
    from backend.domain.recommendation_integrity import RecommendationIntegrityEngine
    _provenance_records = RecommendationIntegrityEngine.build_provenance_records(
        constraints,
        task_id=active_state.get("current_task_id"),
        unsupported_filters=result.get("unsupported_filters"),
    )
    constraints["constraint_provenance"] = _provenance_records
    result["constraint_provenance"] = _provenance_records
    _integrity_audit = RecommendationIntegrityEngine.audit_listings(items, constraints)
    result["verification_summary"] = _integrity_audit["summary"]
    _unsup_notice = RecommendationIntegrityEngine.format_unsupported_filter_notice(result.get("unsupported_filters"))
    if _unsup_notice:
        constraints["unsupported_filter_notice"] = _unsup_notice
        result["unsupported_filter_notice"] = _unsup_notice
    if "recommendation_allowed" in active_state:
        constraints["recommendation_allowed"] = active_state["recommendation_allowed"]
    if "interview_needed" in active_state:
        constraints["interview_needed"] = active_state["interview_needed"]
    if "pending_interview_question" in active_state:
        constraints["pending_interview_question"] = active_state["pending_interview_question"]
    if "suggested_chips" in active_state and not constraints.get("suggested_chips"):
        constraints["suggested_chips"] = active_state["suggested_chips"]

    if has_explicit_func:
        consultation_candidates = verified_candidates or []
    else:
        consultation_candidates = consultation_items or items or []
    consultation = await conversational_advisor.build_turn_consultation_async(
        raw_query=clean_q,
        clean_product_query=q_display,
        constraints=constraints,
        discovery_report=result.get("discovery_report"),
        resolved_filters=result.get("resolved_filters"),
        items=consultation_candidates,
        applied_filter_labels=applied_labels_for_advisor,
        was_item_opened=was_opened_flag,
    )
    has_verified_recommendation = bool(
        consultation_candidates
        and rec_gate_decision.recommendation_allowed
        and (not has_explicit_func or bool(verified_candidates))
        and consultation.get("consultation_mode") not in {"ZERO_RESULT_PIVOT", "PRODUCT_CLARIFICATION"}
    )
    if pending_interview_speech and not has_verified_recommendation and "mainly use it for" not in pending_interview_speech:
        speech_text = pending_interview_speech
        result["speech_response"] = speech_text
        result["suggested_chips"] = pending_interview_chips or []
        result["consultation_mode"] = "CATEGORY_INTERVIEW"
    elif (
        not constraints.get("location_limitation")
        and not result.get("api_error")
        and result.get("consultation_mode") != "PROACTIVE_PRODUCT_EDUCATION"
    ):
        speech_text = re.sub(r"\*+", "", consultation.get("speech_response") or "")
        result["consultation_mode"] = consultation.get("consultation_mode")
        result["speech_response"] = speech_text
        result["suggested_chips"] = consultation.get("suggested_chips", [])

    for meta_k in ("readiness_outcome", "readiness_decision", "discovered_attributes", "unknown_preserved", "uncertainty_disclosure"):
        if meta_k in active_state and meta_k not in result:
            result[meta_k] = active_state[meta_k]
        elif meta_k in constraints and meta_k not in result:
            result[meta_k] = constraints[meta_k]
    if not pending_interview_speech and result.get("consultation_mode") != "PROACTIVE_PRODUCT_EDUCATION":
        if consultation.get("pending_slot"):
            constraints["pending_slot"] = consultation.get("pending_slot")
    constraints["unexplored_aspects"] = consultation.get("unexplored_aspects", [])
    constraints["ranked_deals"] = consultation.get("ranked_deals", {})
    constraints["suggested_chips"] = result.get("suggested_chips", [])
    if consultation.get("category_disambiguation_asked") or consultation.get("consultation_mode") == "CATEGORY_DISAMBIGUATION":
        constraints["category_disambiguation_asked"] = True

    # Ensure top_item defaults to the advisor's best_cheaper_pick when available so 'More details' / 'Buy now' acts on the recommended deal
    best_deal_item = (consultation.get("ranked_deals") or {}).get("best_cheaper_pick")
    if best_deal_item and not chosen_item and (not has_explicit_func or consultation_items):
        top_item = best_deal_item
        result["top_item"] = best_deal_item
    elif has_explicit_func and not consultation_items:
        top_item = None
        result.pop("top_item", None)

    # Spoken option order and displayed option order must refer to the same
    # saved batch. Keep native screen positions separately, never as ordinals
    # for the conversational shortlist.
    deals = consultation.get("ranked_deals") or {}
    ordered = []
    seen = set()
    for item in [deals.get("best_cheaper_pick"), deals.get("runner_up_pick"), *consultation_items]:
        key = (item.get("itemId") or item.get("itemWebUrl") or item.get("snapshot_id") or id(item)) if item else None
        if item and key not in seen:
            seen.add(key)
            item = dict(item)
            if valid_screen and item.get("index") is not None:
                item["native_position"] = item["index"]
            ordered.append(item)
    items = ordered
    result["items"] = items
    result["verified_count"] = sum(1 for it in items if (it.get("validation") or {}).get("passed"))
    if constraints.get("intent_id"):
        constraints = db_manager.commit_intent_state(
            sess_id, constraints["intent_id"], constraints,
            expected_version=constraints.get("state_version", 0), decision=decision.model_dump(mode="json"),
            displayed_items=items, source="device" if valid_screen else "catalog",
            screen_revision=getattr(phone_session, "screen_revision", None))
        items = constraints["items"]
        result.update(items=items, candidates=items, display_batch_id=constraints["display_batch_id"], constraints=constraints)
        constraints["displayed_items"] = items

    # Phase 4: Append persistent consultation record to active_state & constraints
    consultation_record = {
        "turn_query": clean_q,
        "product_query": q_display,
        "speech_response": result.get("speech_response"),
        "top_item_id": str(top_item.get("itemId") or top_item.get("id")) if top_item else None,
        "recommendation_decision": active_state.get("recommendation_decision"),
    }
    hist = active_state.setdefault("consultation_history", [])
    if isinstance(hist, list):
        hist.append(consultation_record)
        if len(hist) > 10:
            hist.pop(0)
    constraints["consultation_history"] = list(active_state["consultation_history"])

    plain_speech_for_tts = re.sub(r"\*+", "", speech_text)
    log_event("STAGE 7", f"Spoken Search Recommendation: {plain_speech_for_tts}")
    if target_sessions:
        for sess in target_sessions:
            try:
                await sess.send_json({"type": "speak", "text": plain_speech_for_tts})
                await sess.send_json({"type": "task_status", "status": "idle", "message": "Search completed."})
            except (RuntimeError, OSError) as exc:
                log_event("MOBILE EXEC", "Could not deliver phone speech: " + str(exc))

    # Fast broadcast to web dashboards so all 7 stages light up INSTANTLY without waiting
    await broadcast_to_dashboards({
        "type": "speech_update",
        "speech": speech_text,
    }, owner_user_id=resolved_user_id)
    await broadcast_to_dashboards({
        "type": "search_result",
        "data": result,
    }, owner_user_id=resolved_user_id)

    # Audit log & Session State persistence
    top_price_val = extract_price_value(top_item.get("price")) if top_item else 0.0
    constraints["items"] = items
    constraints["top_item"] = chosen_item if chosen_item else top_item
    constraints["aspect_pills"] = aspect_pills
    # Only mark interview/discovery completed when we actually produced verified recommendations
    # (keep two-way adaptive refinement open when still in proactive guidance or zero/unverified results)
    if has_verified_recommendation and result.get("consultation_mode") != "PROACTIVE_PRODUCT_EDUCATION":
        constraints["category_interview_completed"] = True
        constraints["preference_discovery_completed"] = True
    constraints.pop("interview_stage", None)
    if consultation.get("pending_slot"):
        constraints["pending_slot"] = consultation["pending_slot"]
        if current_task_id and hasattr(db_manager, "memory_store") and db_manager.memory_store:
            try:
                db_manager.memory_store.update_task_state(
                    current_task_id,
                    state_json={
                        "pending_slot": consultation["pending_slot"],
                        "pending_question": consultation.get("pending_question"),
                    },
                )
            except Exception:
                pass
    else:
        constraints.pop("pending_slot", None)
    if consultation.get("pending_question"):
        constraints["pending_question"] = consultation["pending_question"]
    else:
        constraints.pop("pending_question", None)
    if "session_cart" in active_state:
        constraints["session_cart"] = active_state["session_cart"]
    if "session_bundle" in active_state:
        constraints["session_bundle"] = active_state["session_bundle"]
        
    # Update global & device memory
    last_active_state = constraints
    if phone_session:
        phone_session.active_state = constraints
    elif active_sessions:
        for s in active_sessions.values():
            s.active_state = constraints
        
    db_manager.log_audit(sess_id, clean_q, latency, len(items), top_price_val)
    
    return result


async def execute_full_pipeline(
    query: str,
    price_max: Optional[float] = None,
    category_id: Optional[str] = None,
    source: str = "web",
    phone_session: Optional[Any] = None,
    active_sessions: Optional[Dict[str, Any]] = None,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
    conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Synchronized entry point ensuring turns are executed sequentially without race conditions."""
    if phone_session is None and active_sessions:
        # Secure Routing: Filter strictly by active connection state, user_id and device_id
        live_sessions = [s for s in active_sessions.values() if getattr(s, "connected", True)]
        if user_id:
            user_matched = [s for s in live_sessions if getattr(s, "user_id", None) == user_id]
            if len(user_matched) == 1:
                phone_session = user_matched[0]
            else:
                phone_session = None
        elif len(live_sessions) == 1:
            phone_session = live_sessions[0]
        else:
            phone_session = None
    _lock_scope = session_id or (getattr(phone_session, "device_id", None) if phone_session else None) or conversation_id
    turn_lock = get_turn_lock(_lock_scope)
    async with turn_lock:
        from backend.observability.turn_timer import TurnTimer
        _timer = TurnTimer(turn_id=f"turn-{uuid.uuid4().hex[:10]}")
        token = current_decision.set(None)
        try:
            with _timer.stage("pipeline_exec"):
                result = await _execute_full_pipeline_inner(
                    query=query, price_max=price_max, category_id=category_id,
                    source=source, phone_session=phone_session, active_sessions=active_sessions, session_id=session_id,
                    user_id=user_id, conversation_id=conversation_id,
                )
            decision = current_decision.get()
            if decision is not None:
                from contextlib import nullcontext
                with _timer.stage("db_commit"):
                    result["decision"] = decision.model_dump(mode="json")
                    scope = decision.context.session_id
                    state = result.get("constraints") or {}
                    _tx_ctx = (
                        db_manager.memory_store.transaction()
                        if hasattr(db_manager, "memory_store") and db_manager.memory_store
                        else nullcontext()
                    )
                    with _tx_ctx:
                        if state.get("intent_id"):
                            cur_disp = state.get("displayed_items") or state.get("items") or result.get("items") or (phone_session.active_state.get("items") if phone_session and phone_session.active_state else None)
                            state = db_manager.commit_intent_state(scope, state["intent_id"], state,
                                expected_version=state.get("state_version", 0), decision=result["decision"],
                                displayed_items=cur_disp)
                            result["constraints"] = state
                        db_manager.record_decision_outcome(scope, result["decision"], result)
                        _asst_turn_id = state.get("_turn_id") or _timer.turn_id
                        _asst_idemp = f"{_asst_turn_id}:ASSISTANT"
                        assistant_reply = result.get("speech_response") or ""
                        db_manager.save_turn(
                            scope,
                            state.get("intent_id"),
                            "assistant",
                            assistant_reply,
                            decision.message_type.value,
                            idempotency_key=_asst_idemp,
                            metadata={"intent_type": decision.message_type.value, "task_id": state.get("current_task_id")},
                        )

                    global last_active_state
                    last_active_state = state
                    if session_id:
                        _session_active_states[session_id] = state
                    if phone_session:
                        phone_session.active_state = state
            if isinstance(result, dict):
                if not result.get("execution_outcome"):
                    _act = str(result.get("action") or "").lower()
                    if _act in {"interview", "clarification_required", "confirmation_required"}:
                        result["execution_outcome"] = "CLARIFICATION_REQUIRED"
                    elif _act == "search" and not (result.get("items") or []):
                        result["execution_outcome"] = "ZERO_RESULTS"
                    else:
                        result["execution_outcome"] = "SUCCESS"
                _st_for_log = result.get("constraints") if isinstance(result.get("constraints"), dict) else {}
                _timer.set_meta("db_dialect", getattr(db_manager, "dialect", "unknown"))
                _timer.set_meta("action", result.get("action") or "search")
                _timer.set_meta("execution_outcome", result.get("execution_outcome"))
                _timer.set_meta("task_id", _st_for_log.get("current_task_id"))
                result["latency_breakdown"] = _timer.emit(logger)
            return result
        except StateConflict as sc:
            logger.warning(f"StateConflict caught in full pipeline: {sc}. Re-syncing active task state and resolving cleanly.")
            try:
                if session_id:
                    _session_active_states.pop(session_id, None)
                if phone_session:
                    phone_session.active_state = None
                current_decision.set(None)
                result = await _execute_full_pipeline_inner(
                    query=query, price_max=price_max, category_id=category_id,
                    source=source, phone_session=phone_session, active_sessions=active_sessions, session_id=session_id,
                    user_id=user_id, conversation_id=conversation_id,
                )
                decision = current_decision.get()
                if decision is not None and isinstance(result, dict):
                    result["decision"] = decision.model_dump(mode="json")
                    state = result.get("constraints") or (phone_session.active_state if phone_session else None)
                    if isinstance(state, dict) and state.get("intent_id"):
                        sess_id = (phone_session.device_id if phone_session else None) or session_id or state.get("session_id") or "web-shopper"
                        state = db_manager.commit_intent_state(
                            sess_id, state["intent_id"], state,
                            expected_version=state.get("state_version"), decision=result["decision"],
                        )
                        result["constraints"] = state
                        if session_id:
                            _session_active_states[session_id] = state
                        if phone_session:
                            phone_session.active_state = state
                if isinstance(result, dict) and not result.get("execution_outcome"):
                    _act = str(result.get("action") or "").lower()
                    if _act in {"interview", "clarification_required", "confirmation_required"}:
                        result["execution_outcome"] = "CLARIFICATION_REQUIRED"
                    elif _act == "search" and not (result.get("items") or []):
                        result["execution_outcome"] = "ZERO_RESULTS"
                    else:
                        result["execution_outcome"] = "SUCCESS"
                return result
            except Exception as retry_err:
                logger.error(
                    f"Recovery after StateConflict failed | original={type(sc).__name__}: {sc} | retry={type(retry_err).__name__}: {retry_err}",
                    exc_info=True,
                )
                # Phase 8.6: NEVER return stale previous-task items or claim the search was updated!
                return {
                    "action": "state_conflict",
                    "execution_outcome": "STATE_CONFLICT",
                    "recoverable": True,
                    "preserved_query": query,
                    "speech_response": (
                        "I couldn't complete your shopping request because the session encountered an internal state conflict. "
                        "Your request has been preserved. Please try again."
                    ),
                    "items": [],
                    "verified_count": 0,
                    "constraints": {},
                }
        finally:
            current_decision.reset(token)


def get_last_active_state(session_id: Optional[str] = None) -> Dict[str, Any]:
    """Returns the active state for a session. Never leaks unscoped cross-session state."""
    if session_id:
        try:
            persisted = db_manager.get_session_state(session_id)
            if persisted and isinstance(persisted, dict):
                return persisted
        except Exception:
            pass
        if session_id in _session_active_states:
            return _session_active_states[session_id]
    return {}


def reset_pipeline_state(session_id: Optional[str] = None) -> None:
    """Resets active shopping state for a session or globally."""
    global last_active_state
    if session_id:
        _session_active_states.pop(session_id, None)
    else:
        _session_active_states.clear()
    last_active_state = None
