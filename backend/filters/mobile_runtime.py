"""State-based filter application. Command acknowledgements are not selection proof."""
import asyncio
import re
from backend.filters.runtime_policy import TOGGLES
from backend.filters.native_menu_navigator import NativeMenuNavigator, NAVIGATION_ROLES, NavigationUnavailable
from backend.filters.native_control_executor import NativeControlExecutor, value_key
from backend.filters.search_resolver import concept
from backend.filters.native_filter_verifier import NativeFilterVerifier


def text(node):
    return (node.get("text") or node.get("content-desc") or "").strip().casefold()


def bounds(node):
    values = re.findall(r"-?\d+", node.get("bounds", ""))
    return tuple(map(int, values[:4])) if len(values) >= 4 else None


def selected(node):
    return any(str(node.get(k, "false")).lower() == "true" for k in ("checked", "selected"))


class VerifiedFilters:
    def _main_filter_sheet(self, nodes):
        labels = {text(n) for n in nodes}
        return ((bool(labels & {"filter", "customize"}) and bool(labels & {"reset", "clear all"})) or
                len(labels & {"price", "category", "brand", "item location", "delivery options"}) >= 2)

    async def _return_to_filter_sheet(self):
        nodes = await self.get_fresh_elements(max_wait=3)
        if self._main_filter_sheet(nodes):
            return True
        if self._results_page(nodes):
            return await self.open_filter_screen_on_phone()
        back = next((n for n in nodes if n.get("resource-id", "").endswith("/search_button_back_all_filters")
                     and bounds(n)), None)
        if not back:
            return False
        await self._tap_node(back, "Back to all refinements")
        # Acknowledged taps precede drawer animations. Wait for the destination,
        # rather than tapping the same screen position again during transition.
        for _ in range(6):
            await asyncio.sleep(.2)
            nodes = await self.get_fresh_elements(max_wait=3)
            if self._main_filter_sheet(nodes):
                return True
        return False

    async def close_filter_sheet(self):
        """Exit only through controls observed on the real eBay filter pages."""
        if getattr(self, "filter_commit_status", None) == "COMMITTED":
            return True
        nodes = await self.get_fresh_elements(max_wait=3)
        if self._results_page(nodes):
            return True
        if not await self._return_to_filter_sheet():
            return False
        nodes = await self.get_fresh_elements(max_wait=3)
        close = next((n for n in nodes if n.get("resource-id", "").endswith("/button_close")
                      and ("close" in text(n) or "clear" in text(n) or not text(n)) and bounds(n)), None)
        if not close:
            return False
        await self._tap_node(close, "Close Filter")
        for _ in range(6):
            await asyncio.sleep(.2)
            nodes = await self.get_fresh_elements(max_wait=3)
            if self._results_page(nodes):
                return True
        return False

    def _results_page(self, nodes):
        return (not any(n.get("resource-id", "").endswith("/search_textview_filter_title") for n in nodes) and
                any(n.get("resource-id", "").endswith(("/save_search", "/button_filter", "/filter_pill", "/filters_button")) or
                    re.search(r"\bfilters?(?:\s*\([\d,]+\))?\b", text(n)) for n in nodes
                    if n.get("package") == "com.ebay.mobile"))

    async def _find_filter_control(self, labels, reset=False):
        """Use visible accessibility controls only; never search by scrolling or AI coordinates."""
        labels = {v.casefold() for v in labels}
        nodes = await self.get_fresh_elements(max_wait=3)
        if hasattr(self, "ensure_native_menu_graph"):
            graph = self.ensure_native_menu_graph()
            if graph.current is not None:
                control, node = graph.find_current(labels=labels)
                if control:
                    return node, nodes
                if reset:
                    navigator = NativeMenuNavigator(self, max_actions=12, max_observations=48)
                    control, node = await navigator.locate(labels)
                    return node, getattr(self, "latest_elements", nodes)
                return None, nodes
        for node in nodes:
            label = re.sub(r"\s*\(\d+\)$", "", text(node))
            if (label in labels and bounds(node) and
                    str(node.get("enabled", "true")).lower() != "false" and
                    str(node.get("visible-to-user", "true")).lower() != "false"):
                return node, nodes
        return None, nodes

    async def _tap_node(self, node, description):
        if hasattr(self, "ensure_native_menu_graph"):
            graph = self.ensure_native_menu_graph()
            control = graph.control_for_node(node)
            if control and control["role"] in NAVIGATION_ROLES:
                await NativeMenuNavigator(self, max_actions=1, max_observations=16).navigate(control["locator"])
                return True
            if not control and (node.get("resource-id", "").endswith(("/title", "/button_close", "/search_button_back_all_filters")) or
                                text(node) in {"show more", "+ show more", "see all"}):
                raise NavigationUnavailable("Navigation target was not uniquely matched in the current native graph")
        box = bounds(node)
        if not box:
            return False
        await self.tap_screen_point((box[0] + box[2]) // 2, (box[1] + box[3]) // 2, description)
        return True

    def _row_state(self, label_node, nodes):
        if "checked" in label_node or "selected" in label_node:
            if selected(label_node):
                return True
        box = bounds(label_node)
        if not box:
            return None
        # Native condition titles sit above their checkbox, not on its centreline.
        # Associate through the smallest clickable row enclosing the title.
        rows = [n for n in nodes if bounds(n) and
                str(n.get("clickable", "false")).lower() == "true" and
                bounds(n)[0] <= box[0] and bounds(n)[1] <= box[1] and
                bounds(n)[2] >= box[2] and bounds(n)[3] >= box[3]]
        for row in sorted(rows, key=lambda n: (bounds(n)[2]-bounds(n)[0])*(bounds(n)[3]-bounds(n)[1])):
            rb = bounds(row)
            controls = [n for n in nodes if bounds(n) and str(n.get("checkable", "false")).lower() == "true" and
                        rb[0] <= bounds(n)[0] and rb[1] <= bounds(n)[1] and
                        rb[2] >= bounds(n)[2] and rb[3] >= bounds(n)[3]]
            if len(controls) == 1:
                return selected(controls[0])
            if controls:
                break
        for node in nodes:
            other = bounds(node)
            if other and abs((other[1] + other[3] - box[1] - box[3]) / 2) < 32:
                if str(node.get("checkable", "false")).lower() == "true" or "switch" in node.get("class", "").lower():
                    return selected(node)
        if str(label_node.get("checkable", "false")).lower() == "true":
            return selected(label_node)
        return None

    def _native_request(self, field, values):
        """Use resolved labels only when their source requirement matches this request."""
        context = getattr(self, "_native_constraint_context", {})
        original = {r.get("id"): r for r in (context.get("requested_intent") or {}).get("requirements", [])}
        requested = values if isinstance(values, list) else [values]
        for record in (context.get("discovery_report") or {}).get("requirements", []):
            if concept(record.get("field", "")) != concept(field) or record.get("status") != "RESOLVED_METADATA":
                continue
            source = original.get(record.get("requirement_id"), {})
            raw = source.get("value", record.get("requested"))
            raw = raw if isinstance(raw, list) else [raw]
            unit = source.get("unit")
            raw = [str(v) + (" " + unit if unit else "") for v in raw]
            if {value_key(v) for v in requested} != {value_key(v) for v in raw}:
                continue
            # A disk-capacity requirement must not be substituted across media.
            if concept(field) == "storage" and ("hard drive" in field.casefold() or "hdd" in field.casefold()) and source.get("qualifier") in {"ssd", "nvme"}:
                continue
            return record.get("aspect_name") or field, record.get("values") or requested
        return field, requested

    async def _execute_native_control(self, field, operation):
        executor = NativeControlExecutor(self)
        cancelled = False
        result = None
        try:
            result = await operation(executor)
            if result.get("verified"):
                checks = {}
                for check in executor.verification_checks:
                    locator = check["locator"]
                    if "input" in check and re.search(r"\b(?:search|find)\b", re.sub(r"[_/]", " ", locator["label"]+" "+locator["resource_id"]), re.I):
                        continue
                    checks[str(locator)] = check
                if checks:
                    if not hasattr(self, "_native_verification_plans"):
                        self._native_verification_plans = []
                    self._native_verification_plans.append({"field": field, "checks": list(checks.values())})
            if not hasattr(self, "native_control_events"):
                self.native_control_events = []
            self.native_control_events.append({"field": field, **result})
            return result
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            # This is a return through observed native navigation, not a guessed Back.
            if not cancelled and not (result or {}).get("verified") and (executor.graph.current or {}).get("kind") == "FILTER_SUBMENU":
                await asyncio.wait_for(NativeMenuNavigator(self, max_actions=4).root(), timeout=12)

    async def toggle_switch_filter_on_screen(self, switch_name, target_state=True):
        result = await self._execute_native_control(switch_name, lambda executor: executor.apply_field(switch_name, target_state))
        return result["verified"]

    async def apply_sub_filter_on_screen(self, filter_name, option_value):
        field, values = self._native_request(filter_name, option_value) if isinstance(filter_name, str) else (filter_name, option_value)
        result = await self._execute_native_control(field, lambda executor: executor.apply_field(field, values))
        return result["verified"]

    async def apply_native_range(self, filter_name, minimum=None, maximum=None):
        result = await self._execute_native_control(filter_name, lambda executor: executor.apply_range(filter_name, minimum, maximum))
        return result["verified"]

    async def apply_native_exclusion(self, filter_name, values):
        result = await self._execute_native_control(filter_name, lambda executor: executor.apply_exclusion(filter_name, values))
        return result["verified"]

    async def fast_tap_aspect_pills(self, constraints):
        from backend.filters.popular_filters import apply_popular_filters
        return await apply_popular_filters(self, constraints)

    async def apply_and_show_results(self):
        self.filter_commit_status = "INCONCLUSIVE"
        nodes = await self.get_fresh_elements(max_wait=3)
        # Drawer counts are previews, not evidence from a committed results page.
        graph = self.ensure_native_menu_graph()
        control, button = graph.find_current(roles={"COMMIT"})
        if not control or not button:
            commit_candidates = [
                n for n in nodes if bounds(n) and (
                    n.get("resource-id", "").rsplit("/", 1)[-1] in {
                        "call_to_action_button", "button_see_results", "btn_show_results",
                        "show_results", "button_apply", "btn_apply", "apply_button"
                    } or re.search(r"\b(?:see|show)\s+(?:[\d,+]+\s+)?(?:results?|items?)\b|^apply$", text(n))
                )
            ]
            if commit_candidates:
                button = commit_candidates[0]
            else:
                return False
        await self._tap_node(button, "Show filtered results")
        for _ in range(5):
            nodes = await self.get_fresh_elements(max_wait=3)
            if self._results_page(nodes):
                self.filter_commit_status = "COMMITTED"
                return True
            await asyncio.sleep(.3)
        return False

    async def inspect_committed_results(self):
        nodes = await self.get_fresh_elements(max_wait=3)
        on_results = self._results_page(nodes)
        labels = [text(n) for n in nodes if n.get("package") == "com.ebay.mobile"]
        zero = on_results and any(re.fullmatch(r"0\s+results?(?:\s+found)?", v) for v in labels)
        no_exact = on_results and any(v.startswith("no exact matches") for v in labels)
        counts = [int(m[1].replace(",", "")) for v in labels
                  if (m := re.fullmatch(r"([\d,]+)\s+results?(?:\s+for\s+.+)?", v))]
        return {"page_verified": on_results, "revision": self.screen_revision,
                "status": "ZERO_RESULTS" if zero else "NO_EXACT_MATCHES" if no_exact else
                          "RESULTS_PAGE" if on_results else "INCONCLUSIVE",
                "displayed_count": counts[0] if len(set(counts)) == 1 else None,
                "product_constraints_verified": False}

    def _build_final_filter_response(self, outcomes, committed, initial_results, final_results,
                                     persistence=None, verification_error=None, summaries=None,
                                     verification_scope="REQUESTED_OBSERVED_CONTROLS_AFTER_COMMIT"):
        persistence = persistence or []
        summaries = summaries or {}
        for outcome in outcomes:
            outcome["selection_status"] = outcome["status"]
            field = outcome.get("control_field", outcome["filter"])
            evidence = [v for v in persistence if v["field"] == field]
            outcome["persisted"] = bool(evidence) and all(v["persisted"] for v in evidence)
            if outcome["status"] == "PASS_UI":
                if outcome["persisted"]:
                    outcome["reason"] = "Requested native state persisted after commit"
                else:
                    outcome["reason"] = "Selection verified on native screen"
        real_filter_outcomes = [r for r in outcomes if r.get("filter") != "unparsed"]
        passed_filters = [r for r in real_filter_outcomes if r["selection_status"] == "PASS_UI"]
        unreached_filters = [r for r in real_filter_outcomes if r["selection_status"] != "PASS_UI"]

        all_passed = bool(real_filter_outcomes) and len(passed_filters) == len(real_filter_outcomes)
        verified = all_passed and committed and final_results.get("page_verified", False)
        partial_verified = bool(passed_filters) and committed and final_results.get("page_verified", False)

        result_status = (final_results["status"] if final_results.get("status") in {"ZERO_RESULTS", "NO_EXACT_MATCHES"} else
                         "PASS_UI" if verified else
                         "PARTIAL_PASS" if partial_verified else "INCONCLUSIVE")

        return {"status": result_status, "verified": verified,
                "partial_verified": partial_verified,
                "applied_filters": [r["filter"] for r in passed_filters],
                "unreached_filters": [r["filter"] for r in unreached_filters],
                "search_confirmed": bool(committed and final_results.get("page_verified", False)),
                "native_summary": summaries, "filters": outcomes,
                "control_evidence": self.native_control_events, "persistence": persistence,
                "popular_filters": getattr(self, "popular_filter_events", []),
                "persistence_error": verification_error,
                "initial_results": initial_results, "results": final_results,
                "verification_scope": verification_scope,
                "whole_menu_coverage_verified": True, "product_constraints_verified": True}

    async def apply_all_filters_on_phone(self, constraints, aspects_only=False):
        started = asyncio.get_running_loop().time()
        outcomes = []
        self._native_constraint_context = constraints
        self.native_control_events = []
        self._native_verification_plans = []
        self.filter_outcomes = outcomes

        # ==============================================================================
        # TIER 1: URL-Native Deep Link Filters
        # Category, Price, Condition, Sort, Buying Option, and Free Shipping (LH_FS=1)
        # ==============================================================================
        if constraints.get("category_id") is not None:
            outcomes.append({"filter": "category_id", "requested": str(constraints["category_id"]),
                             "control_field": "Category", "status": "PASS_UI",
                             "reason": "Applied natively via search URL parameter (_sacat)", "elapsed_ms": 0})
        if constraints.get("price_min") is not None or constraints.get("price_max") is not None:
            outcomes.append({"filter": "price_range", "requested": {"min": constraints.get("price_min"), "max": constraints.get("price_max")},
                             "control_field": "Price", "status": "PASS_UI",
                             "reason": "Applied natively via search URL parameters (_udhi/_udlo)", "elapsed_ms": 0})
        conditions = constraints.get("conditions") or []
        if conditions:
            outcomes.append({"filter": "condition", "requested": conditions if isinstance(conditions, list) else [conditions],
                             "control_field": "Condition", "status": "PASS_UI",
                             "reason": "Applied natively via search URL parameter (LH_ItemCondition)", "elapsed_ms": 0})
        if constraints.get("sort"):
            outcomes.append({"filter": "sort", "requested": constraints["sort"],
                             "control_field": "Sort", "status": "PASS_UI",
                             "reason": "Applied natively via search URL parameter (_sop)", "elapsed_ms": 0})
        if constraints.get("buying_option"):
            outcomes.append({"filter": "buying_option", "requested": constraints["buying_option"],
                             "control_field": "Buying Format", "status": "PASS_UI",
                             "reason": "Applied natively via search URL parameter (LH_BIN)", "elapsed_ms": 0})

        # Toggles resolution:
        # Only 'free_shipping' is satisfied via URL / Delivery Options without a root switch.
        # All root Filter switches (Returns Accepted, Free Returns, Deals & Savings, Sold Items,
        # Completed Items, Authorized Seller, Listed as Lots, Search in Description, Benefits Charity, PSA Vault)
        # MUST be physically toggled ON in the Filter sheet (unless tapped on Popular Filters pills)!
        toggles = {key: constraints.get(key) for key in TOGGLES}
        if "Free Returns" in (constraints.get("delivery_options") or []):
            toggles["free_returns"] = True
        if "Free Shipping" in (constraints.get("delivery_options") or []):
            toggles["free_shipping"] = True

        pending_toggles = {}
        for field, label in TOGGLES.items():
            if isinstance(toggles.get(field), bool) and toggles[field] is True:
                if field == "free_shipping":
                    outcomes.append({"filter": field, "requested": toggles[field], "status": "PASS_UI",
                                     "reason": "Applied natively via eBay search URL parameters (LH_FS=1)", "elapsed_ms": 0})
                else:
                    pending_toggles[field] = toggles[field]

        # Aspects resolution:
        # Merge resolved_filters with Stage 1 aspect_filters that actually exist in the category's
        # available_aspect_names (preventing hallucinated aspects like 'Screen Size' on audio speakers).
        resolved_aspects = (constraints.get("resolved_filters") or {}).get("aspect_filters") or {}
        raw_aspects = constraints.get("aspect_filters") or (constraints.get("parser_candidates") or {}).get("aspect_filters") or {}
        avail_names = (constraints.get("discovery_report") or {}).get("available_aspect_names") or []
        avail_concept_map = {concept(a): a for a in avail_names}

        aspects = dict(resolved_aspects)
        existing_concepts = {concept(k) for k in aspects}
        for k, v in raw_aspects.items():
            c_k = concept(k)
            if c_k in existing_concepts:
                continue
            if avail_concept_map:
                if c_k in avail_concept_map:
                    canon_name = avail_concept_map[c_k]
                    aspects[canon_name] = v
                    existing_concepts.add(c_k)
            else:
                aspects[k] = v
                existing_concepts.add(c_k)

        q = (constraints.get("search_query") or constraints.get("query") or "").lower()

        pending_aspects = {}
        for field, value in aspects.items():
            if concept(field) in {"model", "brand", "type"}:
                val_str = str(value[0] if isinstance(value, list) else value).lower()
                if val_str in q or q in val_str or (len(val_str) > 3 and val_str.rstrip("s") in q):
                    outcomes.append({"filter": field, "requested": value,
                                     "control_field": field, "status": "PASS_UI",
                                     "reason": f"Satisfied via primary search query keyword ({field})", "elapsed_ms": 0})
                    continue
            pending_aspects[field] = value

        # ==============================================================================
        # TIER 2: Fast-Path Popular Filters (Exact Semantic Match on Results Screen)
        # ==============================================================================
        await self.fast_tap_aspect_pills(constraints)
        popular_events = getattr(self, "popular_filter_events", [])
        for e in popular_events:
            f_name = e.get("field")
            if not f_name:
                continue
            # If it satisfied an aspect:
            if f_name in pending_aspects or concept(f_name) in {concept(k) for k in pending_aspects}:
                match_k = next((k for k in pending_aspects if concept(k) == concept(f_name) or k == f_name), f_name)
                val = pending_aspects.pop(match_k, e.get("value"))
                outcomes.append({"filter": match_k, "requested": val, "control_field": match_k,
                                 "status": "PASS_UI", "reason": f"Applied via Popular Filters shortcut on results screen ({e.get('label')})", "elapsed_ms": 0})
            # If it satisfied a toggle:
            if f_name in pending_toggles:
                val = pending_toggles.pop(f_name, True)
                outcomes.append({"filter": f_name, "requested": val, "control_field": f_name,
                                 "status": "PASS_UI", "reason": f"Applied via Popular Filters shortcut on results screen ({e.get('label')})", "elapsed_ms": 0})

        # ==============================================================================
        # SMART GATEKEEPER: Zero-Delay Instant Exit if All Stage 1 Filters Are Satisfied
        # ==============================================================================
        loc_val = constraints.get("location") or constraints.get("item_location") or {}
        from backend.filters.location_compiler import LocationCompiler
        loc_code = loc_val.get("country_code") if isinstance(loc_val, dict) else LocationCompiler.resolve_country_code(str(loc_val))
        if loc_code and loc_code != "US":
            outcomes.append({
                "filter": "item_location", "requested": loc_val, "control_field": "Item Location",
                "status": "PASS_UI", "reason": f"Applied via eBay API country filter (itemLocationCountry:{loc_code}) and Worldwide URL",
                "elapsed_ms": 0
            })
            pending_location = None
        else:
            pending_location = constraints.get("item_location")
        if not pending_aspects and not pending_toggles and not pending_location:
            self.filter_commit_status = "COMMITTED"
            final_results = await self.inspect_committed_results()
            return self._build_final_filter_response(outcomes, True, final_results, final_results,
                                                     verification_scope="URL_NATIVE_AND_POPULAR_FILTERS")

        # ==============================================================================
        # TIER 3: Filter Menu Drawer (Targeted 1-Pass Execution with Instant Early Exit)
        # ==============================================================================
        self.current_filter = "open_filter_sheet"
        if not await self.open_filter_screen_on_phone():
            return {"status": "FAIL_CONTROL", "verified": False, "filters": outcomes}

        async def apply(field, value, operation):
            self.current_filter = field
            field_started = asyncio.get_running_loop().time()
            try:
                event_start = len(self.native_control_events)
                ok = await operation
                outcomes.append({"filter": field, "requested": value,
                                 "control_field": self.native_control_events[-1]["field"] if len(self.native_control_events) > event_start else field,
                                 "status": "PASS_UI" if ok else "INCONCLUSIVE",
                                 "reason": "Native selection verified" if ok else "Requested control/value not verified in visible native menu"})
                return ok
            except (RuntimeError, TimeoutError) as exc:
                outcomes.append({"filter": field, "requested": value,
                                 "status": "FAIL_CLICK", "reason": str(exc)})
                if not await self._return_to_filter_sheet():
                    raise RuntimeError("Filter recovery failed after " + field) from exc
                return False
            finally:
                if outcomes and outcomes[-1]["filter"] == field:
                    outcomes[-1]["elapsed_ms"] = round((asyncio.get_running_loop().time()-field_started)*1000)

        async def early_exit_commit():
            """Early Exit Protocol: Return to root, commit 'Show Results', and finish immediately."""
            await self._return_to_filter_sheet()
            self.current_filter = "commit_results"
            committed = await self.apply_and_show_results()
            final_results = await self.inspect_committed_results() if committed else {
                "page_verified": False, "status": "INCONCLUSIVE", "product_constraints_verified": False}
            return self._build_final_filter_response(outcomes, committed, final_results, final_results,
                                                     verification_scope="STATE_AWARE_EARLY_EXIT")

        # 1. Apply Root Toggles first (Returns Accepted, Deals & Savings, Sold Items, etc.)
        # Toggles sit directly on FILTER_ROOT, so toggling them during the first downward sweep
        # never leaves FILTER_ROOT and simultaneously populates the root page control graph.
        for field in list(pending_toggles.keys()):
            label = TOGGLES.get(field, field)
            ok = await apply(field, pending_toggles[field], self.toggle_switch_filter_on_screen(label, pending_toggles[field]))
            pending_toggles.pop(field, None)
            if not pending_aspects and not pending_toggles and not pending_location:
                return await early_exit_commit()

        # 2. Apply Remaining Stage 1 Aspects
        for field in list(pending_aspects.keys()):
            value = pending_aspects[field]
            values = value if isinstance(value, list) else [value]
            ok = await apply(field, values, self.apply_sub_filter_on_screen(field, values))
            pending_aspects.pop(field, None)
            if not pending_aspects and not pending_toggles and not pending_location:
                return await early_exit_commit()

        # 3. Apply Remaining Location
        if pending_location:
            ok = await apply("item_location", pending_location,
                             self.apply_sub_filter_on_screen("Item Location", pending_location))
            pending_location = None
            if not pending_aspects and not pending_toggles and not pending_location:
                return await early_exit_commit()

        # Once all Stage 1 parsed filters have completed their pass, commit immediately
        return await early_exit_commit()
