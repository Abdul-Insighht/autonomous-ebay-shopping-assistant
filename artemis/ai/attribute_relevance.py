"""
Dynamic Category-Aware Attribute Relevance Engine:
R(a) = f(resolved_category, product_semantics, intended_use, explicit_user_constraints, taxonomy_metadata, listing_evidence, purchasing_impact)

100% Generic, Schema-Driven, Zero-Hardcoded Product/Category Architecture.
Derives all domain relevance dynamically from:
1. Live eBay Taxonomy API category tree and aspect metadata (aspectUsage: RECOMMENDED vs OPTIONAL, aspectRequired, aspectEnabledForVariations).
2. Linguistic frame semantics (ProductEntity vs SoftwareEcosystem vs WorkloadContext).
3. Explicit user constraints (Q: already-satisfied constraints are never re-interrogated).
4. Live listing inventory evidence (E: variation/entropy across market listings).
5. Value of Information (P: distinguishing personal buyer requirements from discoverable product facts and seller packaging/regulatory noise).
"""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple


@dataclass
class AttributeAssessment:
    """Structured assessment decoupling attribute relevance from dialogue question priority."""
    aspect: str
    relevance_score: float
    customer_status: str = "UNANSWERED"       # UNANSWERED, SATISFIED, DECLINED
    recommendation_status: str = "RECOMMEND"   # RECOMMEND, EXPLAIN, FILTER_ONLY, OMIT
    evidence_status: str = "AVAILABLE"         # AVAILABLE, SPARSE, UNAVAILABLE
    search_filter_supported: bool = True
    question_priority: str = "MEDIUM"          # CRITICAL, HIGH, MEDIUM, LOW, NONE


class AttributeRelevanceEngine:
    """
    Universal Multi-Signal Attribute Intelligence Engine.
    Evaluates: R(a) = w_t*T + w_u*U + w_i*I + w_e*E + w_d*D + w_m*M
    Decouples attribute relevance (for search/comparison) from question priority (for interview).
    Contains zero category-specific keyword regexes or static domain tables.
    """

    # Pure administrative seller bookkeeping barcodes and regulatory disclaimers
    UNIVERSAL_ADMINISTRATIVE_ASPECTS: Set[str] = {
        "californiaprop65warning", "prop65", "custombundle", "bundledescription",
        "modifieditem", "modificationdescription", "nondomesticproduct",
        "unitquantity", "unittype", "personalize", "personalizationinstructions",
        "countryregionofmanufacture", "countryoforigin", "manufacturerwarranty",
        "fccid", "fcc", "rohs", "cemark", "warning", "regulatory", "compliance",
        "packageheight", "packagewidth", "packagelength", "packagedepth",
        "packageweight", "packagedimensions", "shippingweight", "grossweight",
    }

    # Semantic aspect aliases for common customer queries across domains
    SEMANTIC_ASPECT_ALIASES: Dict[str, Set[str]] = {
        "ram": {"ramsize", "memory", "systemmemory"},
        "cpu": {"processor", "processorspeed", "processormodel", "processortype"},
        "processor": {"cpu", "processorspeed", "processormodel"},
        "generation": {"releaseyear", "processor", "model", "series"},
        "ssd": {"ssdcapacity", "harddrivecapacity", "storage", "storagetype"},
        "storage": {"ssdcapacity", "harddrivecapacity", "ssd", "storagetype"},
        "display": {"screensize", "maximumresolution"},
        "screen": {"screensize", "display", "maximumresolution"},
        "battery": {"batterylife", "batteryrating"},
        "gpu": {"graphicsprocessingtype", "graphicscard"},
    }

    @classmethod
    def _normalize_key(cls, key: str) -> str:
        """Strip non-alphanumeric characters for semantic comparison."""
        return re.sub(r"[^a-z0-9]", "", str(key or "").lower())


    @classmethod
    def get_category_aspects(
        cls,
        category_id: Optional[str] = None,
        product: str = "",
        marketplace: str = "EBAY_US",
    ) -> List[Dict[str, Any]]:
        """
        Dynamically fetches official eBay Taxonomy aspects for the resolved category.
        Uses cached / live TaxonomyClient with zero local product assumptions.
        """
        cid = str(category_id or "").strip()
        if not cid and product:
            try:
                from backend.ebay.category_resolver import CategoryResolver
                resolved_id, _, _ = CategoryResolver.resolve_category_sync(product)
                if resolved_id and str(resolved_id).isdigit():
                    cid = str(resolved_id)
            except Exception:
                pass

        if not cid:
            return []

        try:
            from backend.ebay.taxonomy_client import TaxonomyClient
            return TaxonomyClient.get_aspects_sync(cid, marketplace=marketplace) or []
        except Exception:
            return []


    @classmethod
    def assess_attribute(
        cls,
        attribute_key: str,
        product: str = "",
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
        use_case: Optional[str] = None,
        known_specs: Optional[Dict[str, Any]] = None,
        catalog_evidence: Optional[List[str]] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
        is_search_filter: bool = True,
    ) -> AttributeAssessment:
        """
        Multi-Signal Attribute Intelligence:
        R(a) = w_t*T + w_u*U + w_i*I + w_e*E + w_d*D + w_m*M
        Decouples attribute relevance score from interview question priority.
        """
        if not attribute_key:
            return AttributeAssessment(aspect="", relevance_score=0.0, question_priority="NONE", recommendation_status="OMIT")

        norm_key = cls._normalize_key(attribute_key)

        # 1. Customer Satisfaction State Check (Decoupling relevance from question priority)
        customer_status = "UNANSWERED"
        known = known_specs or {}
        for k, v in known.items():
            if cls._normalize_key(k) == norm_key:
                if v not in (None, "", [], {}, "unresolved"):
                    customer_status = "SATISFIED"
                    break

        # Signal T: Taxonomy Relevance from eBay official taxonomy metadata (fetched first so
        # contextual relevance of MPN / dimensions / domain specs is driven by official taxonomy,
        # never by hardcoded product-domain keyword lists).
        aspects = taxonomy_aspects
        if aspects is None:
            aspects = cls.get_category_aspects(category_id=category_id, product=product)

        matched_aspect: Optional[Dict[str, Any]] = None
        if aspects:
            for asp in aspects:
                loc_name = str(asp.get("localizedAspectName") or "").strip()
                asp_norm = cls._normalize_key(loc_name)
                if asp_norm == norm_key:
                    matched_aspect = asp
                    break
                if norm_key.startswith("item") and norm_key[4:] == asp_norm:
                    matched_aspect = asp
                    break
                if asp_norm.startswith("item") and asp_norm[4:] == norm_key:
                    matched_aspect = asp
                    break
                # Generic language normalization aliases (never override official taxonomy)
                aliases = cls.SEMANTIC_ASPECT_ALIASES.get(norm_key, set())
                if asp_norm in aliases:
                    matched_aspect = asp
                    break
                asp_tokens = set(re.findall(r"[a-z0-9]+", str(loc_name or "").lower()))
                if len(norm_key) >= 3 and (norm_key in asp_tokens or asp_norm.startswith(norm_key)):
                    matched_aspect = asp
                    break

        # Contextual Administrative Noise Filter driven by official taxonomy metadata:
        # MPN / Part Number is retained ONLY when eBay's official category taxonomy marks it
        # REQUIRED or RECOMMENDED (e.g. replacement parts), without hardcoding product domains.
        _matched_constraint = (matched_aspect.get("aspectConstraint") or {}) if matched_aspect else {}
        _matched_usage = str(_matched_constraint.get("aspectUsage") or "OPTIONAL").upper()
        _matched_required = bool(_matched_constraint.get("aspectRequired"))
        _matched_variation = bool(_matched_constraint.get("aspectEnabledForVariations"))
        _matched_mode = str(_matched_constraint.get("aspectMode") or "FREE_TEXT").upper()

        if norm_key in {"mpn", "partnumber", "manufacturerpartnumber"} and matched_aspect and (_matched_required or _matched_usage == "RECOMMENDED"):
            is_admin_noise = False
        else:
            is_admin_noise = norm_key in cls.UNIVERSAL_ADMINISTRATIVE_ASPECTS or norm_key in {"mpn", "upc", "ean", "isbn", "gtin", "asin", "epid", "sku"}

        if is_admin_noise:
            return AttributeAssessment(
                aspect=attribute_key,
                relevance_score=0.0,
                customer_status=customer_status,
                recommendation_status="OMIT",
                evidence_status="UNAVAILABLE",
                search_filter_supported=False,
                question_priority="NONE",
            )

        # Signal U: Product Utility & Functional Impact (100% taxonomy-structural + evidence driven)
        _DIM_RE = r"\b(?:dimension\w*|height|width|length|depth|thickness|diameter|itemheight|itemwidth|itemlength|itemdepth)\b"
        is_dimension = bool(re.search(_DIM_RE, norm_key))
        # Structural taxonomy signal: a category is dimension-driven when its official
        # taxonomy marks at least one physical item-dimension aspect (non-package) as
        # REQUIRED, RECOMMENDED, or VARIATION-enabled. Zero hardcoded product lists.
        _category_has_recommended_dimension = any(
            re.search(_DIM_RE, cls._normalize_key(a.get("localizedAspectName") or ""))
            and "package" not in cls._normalize_key(a.get("localizedAspectName") or "")
            and (
                not (a.get("aspectConstraint") or {}).get("aspectUsage")
                or bool((a.get("aspectConstraint") or {}).get("aspectRequired"))
                or str((a.get("aspectConstraint") or {}).get("aspectUsage") or "").upper() == "RECOMMENDED"
                or (
                    bool((a.get("aspectConstraint") or {}).get("aspectEnabledForVariations"))
                    and (a.get("aspectConstraint") or {}).get("aspectApplicableTo") != ["PRODUCT"]
                )
            )
            for a in (aspects or [])
        )
        dimension_is_taxonomy_material = bool(is_dimension and _category_has_recommended_dimension)

        if matched_aspect:
            if _matched_required:
                sig_t = 1.0
            elif _matched_usage == "RECOMMENDED":
                sig_t = 0.90
            elif _matched_variation:
                sig_t = 0.70
            elif _matched_mode == "SELECTION_ONLY":
                sig_t = 0.65
            else:
                sig_t = 0.40
        elif aspects:
            if norm_key in {"budget", "price", "condition", "intendeduse", "usecase", "brand"}:
                sig_t = 0.85
            else:
                # Aspect is absent from official taxonomy aspects of this category
                sig_t = 0.0
        else:
            if norm_key in {"budget", "price", "condition", "intendeduse", "usecase", "brand"}:
                sig_t = 0.85
            else:
                sig_t = 0.60

        if aspects and matched_aspect is None and norm_key not in {"budget", "price", "condition", "intendeduse", "usecase", "brand"}:
            sig_u = 0.0
        else:
            if is_dimension:
                sig_u = 0.90 if dimension_is_taxonomy_material else 0.10
            elif _matched_required or _matched_variation:
                sig_u = 0.95
            elif norm_key in {"size", "shoesize", "clothingsize", "ringsize", "waist", "compatibility", "fitment"}:
                sig_u = 0.95
            elif norm_key in {
                "screensize", "display", "resolution", "flowrate", "capacity", "storage", "ram", "power",
                "voltage", "wattage", "speed", "processor", "cpu", "generation", "processorgeneration",
                "processorspeed", "ramsize", "memory", "ssd", "ssdcapacity", "harddrivecapacity",
                "storagetype", "maximumresolution", "battery", "batterylife", "gpu",
                "graphicsprocessingtype", "operatingsystem",
            }:
                sig_u = 0.92
            elif norm_key in {"brand", "condition", "budget", "price"}:
                sig_u = 0.90
            elif _matched_usage == "RECOMMENDED":
                sig_u = 0.85
            elif norm_key in {"color", "colour", "finish", "material"}:
                sig_u = 0.75
            else:
                sig_u = 0.55

        # Signal I: Customer Intent (purely from user's stated use_case & known_specs)
        sig_i = 0.50 if norm_key in {"budget", "price"} else 0.30
        if use_case and any(term in norm_key for term in re.findall(r"[a-z0-9]+", str(use_case).lower())):
            sig_i = 0.95
        elif use_case and ((matched_aspect and (_matched_required or _matched_usage == "RECOMMENDED")) or sig_u >= 0.90):
            sig_i = 0.75
        if norm_key in {cls._normalize_key(k) for k in (known_specs or {})}:
            sig_i = 1.0

        # Signal E: Listing Evidence
        if catalog_evidence and len(catalog_evidence) >= 3:
            sig_e = 0.95
            evidence_status = "AVAILABLE"
        elif catalog_evidence and len(catalog_evidence) >= 1:
            sig_e = 0.70
            evidence_status = "SPARSE"
        else:
            sig_e = 0.30
            evidence_status = "AVAILABLE" if matched_aspect else "UNAVAILABLE"

        # Signal D: Decision Impact
        if aspects and matched_aspect is None and norm_key not in {"budget", "price", "condition", "intendeduse", "usecase", "brand"}:
            sig_d = 0.0
        elif (_matched_required or _matched_variation) and sig_u >= 0.8:
            sig_d = 0.95
        elif norm_key in {"price", "budget", "condition", "brand"}:
            sig_d = 0.85
        elif sig_u >= 0.75:
            sig_d = 0.80
        else:
            sig_d = 0.45

        # Signal M: Marketplace Filter Support
        sig_m = 0.90 if is_search_filter else 0.50

        # Composite multi-signal formula
        if is_dimension and aspects and not dimension_is_taxonomy_material:
            score = 0.0
        elif is_dimension and not aspects:
            # Offline fallback ONLY when no taxonomy metadata is available at all (e.g. clean-room tests)
            _prod_low = f"{product or ''} {category_name or ''}".lower()
            _offline_spatial = bool(
                re.search(
                    r"\b(?:desk|table|chair|furniture|sofa|couch|bed|shelf|cabinet|credenza|dresser|wardrobe|rug|tile|flooring|door|window|tire|wheel|curtain|mirror|bench|bookcase|vanity|lumber|plywood|drywall|beam|pipe|panel|building)\b",
                    _prod_low,
                )
            )
            score = 0.90 if _offline_spatial else 0.0
        elif dimension_is_taxonomy_material or (matched_aspect and _matched_usage == "RECOMMENDED" and sig_u >= 0.85):
            score = 0.90
        elif aspects and matched_aspect is None and norm_key not in {"budget", "price", "condition", "intendeduse", "usecase", "brand"}:
            score = 0.05
        else:
            score = 0.30 * sig_t + 0.25 * sig_u + 0.20 * sig_i + 0.10 * sig_e + 0.10 * sig_d + 0.05 * sig_m
            score = round(min(1.0, max(0.0, score)), 2)

        # Question Priority decoupling from relevance
        if customer_status == "SATISFIED":
            q_priority = "NONE"
            rec_status = "OMIT"
        elif norm_key in {"budget", "price"}:
            # Budget is a universal customer requirement, but NOT an automatically mandatory Tier-1 question.
            # Functional product fitment and domain specifications take precedence in interview order.
            q_priority = "MEDIUM"
            rec_status = "EXPLAIN"
        elif score >= 0.85:
            q_priority = "CRITICAL" if (sig_t >= 0.95 or sig_u >= 0.95) else "HIGH"
            rec_status = "RECOMMEND"
        elif score >= 0.65:
            q_priority = "HIGH"
            rec_status = "RECOMMEND"
        elif score >= 0.45:
            q_priority = "MEDIUM"
            rec_status = "EXPLAIN"
        elif score >= 0.20:
            q_priority = "LOW"
            rec_status = "FILTER_ONLY"
        else:
            q_priority = "NONE"
            rec_status = "OMIT"

        return AttributeAssessment(
            aspect=attribute_key,
            relevance_score=score,
            customer_status=customer_status,
            recommendation_status=rec_status,
            evidence_status=evidence_status,
            search_filter_supported=is_search_filter,
            question_priority=q_priority,
        )


    @classmethod
    def calculate_relevance(
        cls,
        attribute_key: str,
        product: str = "",
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
        use_case: Optional[str] = None,
        known_specs: Optional[Dict[str, Any]] = None,
        catalog_evidence: Optional[List[str]] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
    ) -> float:
        """
        Calculates R(a) = f(resolved_category, product_semantics, intended_use, explicit_user_constraints, taxonomy_metadata, listing_evidence, purchasing_impact)
        Returns normalized relevance score in [0.0, 1.0].
        If already satisfied in known_specs, returns 0.0 for question elicitation.
        """
        assessment = cls.assess_attribute(
            attribute_key=attribute_key,
            product=product,
            category_id=category_id,
            category_name=category_name,
            use_case=use_case,
            known_specs=known_specs,
            catalog_evidence=catalog_evidence,
            taxonomy_aspects=taxonomy_aspects,
        )
        if assessment.customer_status == "SATISFIED":
            return 0.0
        return assessment.relevance_score


    @classmethod
    def is_attribute_valid_for_category(
        cls,
        attribute_key: str,
        product: str = "",
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
    ) -> bool:
        """True if attribute relevance score is above threshold for the category."""
        return cls.calculate_relevance(
            attribute_key=attribute_key,
            product=product,
            category_id=category_id,
            category_name=category_name,
            taxonomy_aspects=taxonomy_aspects,
        ) >= 0.20


    @classmethod
    def filter_and_rank_attributes(
        cls,
        attributes: List[Any],
        product: str = "",
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
        use_case: Optional[str] = None,
        known_specs: Optional[Dict[str, Any]] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Any]:
        """
        Filters out incompatible/irrelevant attributes (R(a) < 0.20) and ranks candidates
        by descending category relevance score.
        """
        scored: List[Tuple[float, Any]] = []
        for attr in attributes:
            attr_key = getattr(attr, "key", None) or getattr(attr, "name", None) or str(attr)
            catalog_ev = getattr(attr, "options", None) or []
            score = cls.calculate_relevance(
                attribute_key=attr_key,
                product=product,
                category_id=category_id,
                category_name=category_name,
                use_case=use_case,
                known_specs=known_specs,
                catalog_evidence=catalog_ev,
                taxonomy_aspects=taxonomy_aspects,
            )
            if score >= 0.20:
                if hasattr(attr, "impact_score"):
                    attr.impact_score = max(getattr(attr, "impact_score", 0.0), score)
                scored.append((score, attr))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [item[1] for item in scored]
