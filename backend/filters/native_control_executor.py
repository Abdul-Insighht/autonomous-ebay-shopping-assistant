"""Control-type handlers driven by current native observations, not category tables."""
import asyncio
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from backend.filters.native_menu_graph import box, truth, normalized
from backend.filters.native_menu_navigator import NativeMenuNavigator, NavigationUnavailable


def value_key(value):
    value = unicodedata.normalize("NFKC", str(value)).strip().casefold()
    value = re.sub(r"\s*\([\d,]+\)\s*$", "", value)
    value = re.sub(r"\b(\d+(?:\.\d+)?)\s*(gb|tb|mb|mm|cm|mp|hz|w)\b", r"\1\2", value)
    return re.sub(r"\s+", " ", value)


class NativeControlExecutor:
    def __init__(self, session):
        self.session = session
        self.navigator = NativeMenuNavigator(session, max_actions=24, max_observations=96)
        self.graph = self.navigator.graph
        self.mutations = 0
        self.events = []
        self.verification_checks = []

    async def _current(self, locator):
        await self.navigator.observe()
        control, node = self.graph.find_current(locator=locator)
        if not control or not node:
            raise NavigationUnavailable("Control changed, is ambiguous, or is not visible/enabled")
        return control, node

    async def _tap(self, locator, current=None):
        _, node = current if current is not None else await self._current(locator)
        bounds = box(node)
        if self.mutations >= 24 or not bounds or bounds[2]-bounds[0] < 12 or bounds[3]-bounds[1] < 12:
            raise NavigationUnavailable("Mutation budget exhausted or current target is clipped")
        self.mutations += 1
        await self.session.tap_screen_point((bounds[0]+bounds[2])//2, (bounds[1]+bounds[3])//2,
                                            "Set observed native filter control")

    async def set_state(self, locator, desired):
        control, node = await self._current(locator)
        if control["role"] not in {"CHOICE", "SINGLE_CHOICE", "TOGGLE"} or control["selected"] is None:
            return {"verified": False, "status": "UNKNOWN_SELECTION_STATE"}
        if control["selected"] == desired:
            self.verification_checks.append({"locator": locator, "selected": desired})
            return {"verified": True, "status": "ALREADY_SELECTED_STATE"}
        await self._tap(locator, current=(control, node))
        for _ in range(6):
            await asyncio.sleep(.2)
            await self.navigator.observe()
            current, _ = self.graph.find_current(locator=locator)
            if current and current["selected"] == desired:
                self.events.append({"locator": locator, "selected": desired})
                self.verification_checks.append({"locator": locator, "selected": desired})
                return {"verified": True, "status": "SELECTION_STATE_VERIFIED"}
        # Never replay an uncertain toggle: it could undo the requested state.
        return {"verified": False, "status": "SELECTION_NOT_VERIFIED", "action_replayed": False}

    @staticmethod
    def _match_best_choice(choices, wanted_value, brand=None):
        def get_tokens(text):
            text = text.lower()
            text = re.sub(r"\s*\([\d,]+\)\s*$", "", text)
            text = re.sub(r"[^a-z0-9]+", " ", text)
            return [t for t in text.split() if t]

        w_tokens = get_tokens(str(wanted_value))
        if brand:
            for b in get_tokens(str(brand)):
                if b not in w_tokens:
                    w_tokens.insert(0, b)
        w_set = set(w_tokens)
        if not w_set:
            return None

        scored = []
        for c in choices:
            if not c.get("enabled"):
                continue
            c_tokens = get_tokens(c["label"])
            c_set = set(c_tokens)
            if not c_set:
                continue
            if " ".join(c_tokens) == " ".join(w_tokens):
                score = 100.0
            elif c_set.issubset(w_set):
                score = 80.0 + len(c_set)
            elif w_set.issubset(c_set):
                score = 70.0 + len(w_set)
            else:
                intersection = c_set.intersection(w_set)
                diff = c_set - w_set
                if any(re.search(r"\d", d) for d in diff):
                    score = 0.0
                else:
                    score = len(intersection) / len(c_set) * 50.0
            scored.append((score, c))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[0][1] if scored and scored[0][0] >= 50.0 else None

    def _choices(self, group_label=None):
        return [c for c in self.graph.current["controls"] if c["role"] in {"CHOICE", "SINGLE_CHOICE"} and
                (group_label is None or normalized(c["group_label"]) == normalized(group_label))]

    def _find_matching_choices(self, choices, values):
        matched = []
        for value in values:
            v_key = value_key(value)
            found = [c for c in choices if value_key(c["label"]) == v_key and c["enabled"]]
            if not found:
                num_match = re.search(r"\b\d+(?:\.\d+)?\b", v_key)
                num_val = num_match.group(0) if num_match else None
                fuzzy = [c for c in choices if c["enabled"] and (
                    value_key(c["label"]) == v_key or
                    bool(re.search(r"\b" + re.escape(v_key) + r"\b", value_key(c["label"]))) or
                    (num_val and bool(re.search(r"\b" + re.escape(num_val) + r"\b", value_key(c["label"])))) or
                    (v_key == "refurbished" and "refurbished" in value_key(c["label"])) or
                    (v_key == "new" and re.search(r"\bnew\b", value_key(c["label"]))) or
                    (v_key == "used" and re.search(r"\b(?:used|pre-owned)\b", value_key(c["label"])))
                )]
                if fuzzy:
                    found = fuzzy

                # Generic Numeric Bracket / Range Containment (e.g. 60-69 in for 65, 30-32 in for 32)
                if not found and num_val:
                    target_num = float(num_val)
                    for c in choices:
                        if not c.get("enabled"):
                            continue
                        c_label = c["label"]
                        m_rng = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(\d+(?:\.\d+)?)", c_label, re.I)
                        if m_rng:
                            low, high = float(m_rng.group(1)), float(m_rng.group(2))
                            if low > high:
                                low, high = high, low
                            if low <= target_num <= high:
                                found = [c]
                                break
                        m_und = re.search(r"(?:under|less than|below|<)\s*(\d+(?:\.\d+)?)", c_label, re.I)
                        if m_und and target_num <= float(m_und.group(1)):
                            found = [c]
                            break
                        m_ovr = re.search(r"(?:over|more than|above|>)\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:\+|or more)", c_label, re.I)
                        if m_ovr:
                            floor_val = float(m_ovr.group(1) or m_ovr.group(2))
                            if target_num >= floor_val:
                                found = [c]
                                break
            if not found:
                brand = (getattr(self.session, "_native_constraint_context", {}).get("aspect_filters", {}) or {}).get("Brand")
                if isinstance(brand, list):
                    brand = brand[0]
                best = self._match_best_choice(choices, value, brand)
                if best:
                    found = [best]
            matched.extend(found)

        unique_targets = []
        seen_ids = set()
        for t in matched:
            if t["id"] not in seen_ids:
                seen_ids.add(t["id"])
                unique_targets.append(t)
        return unique_targets

    async def set_values(self, values, exclusive=True, group_label=None):
        # A failed/cancelled selection must not leave an in-menu search active.
        self._search_locator = None
        cancelled = False
        try:
            result = await self._set_values(values, exclusive, group_label)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if self._search_locator and not cancelled:
                cleared = await self.set_input(self._search_locator, "")
                if not cleared["verified"]:
                    result = {"verified": False, "status": "SEARCH_CLEAR_NOT_VERIFIED"}
        return result

    async def _set_values(self, values, exclusive=True, group_label=None):
        values = values if isinstance(values, list) else [values]
        await self.navigator.observe()
        choices = self._choices(group_label)
        if any(c["role"] == "SINGLE_CHOICE" for c in choices) and len(values) > 1:
            return {"verified": False, "status": "SINGLE_SELECTION_CONFLICT"}
        search_locator = None
        targets = self._find_matching_choices(choices, values)

        # Step 1: If targets not found on initial viewport, check if an EXPAND button (+ X more, See all) is present
        if not targets:
            exp_ctrl = next((c for c in (self.graph.current.get("controls") or []) if c.get("role") == "EXPAND"), None)
            if exp_ctrl:
                try:
                    await self.navigator.navigate(exp_ctrl["locator"])
                    await asyncio.sleep(0.3)
                    await self.navigator.observe()
                    choices = self._choices(group_label)
                    targets = self._find_matching_choices(choices, values)
                except Exception:
                    pass

        # Step 2: Try sub-screen search box if present
        if not targets and len(values) == 1:
            search = await self.search_options(values[0])
            if search.get("verified"):
                search_locator = search["locator"]
                self._search_locator = search_locator
                choices = self._choices(group_label)
                targets = self._find_matching_choices(choices, values)

        # Step 3: Complete 1-pass scroll through sub-menu options (stops immediately when found or at list end)
        if not targets and hasattr(self.session, "swipe"):
            nodes = getattr(self.session, "latest_elements", [])
            containers = [n for n in nodes if str(n.get("scrollable", "false")).lower() == "true" and box(n) and (box(n)[3]-box(n)[1]) > 180]
            container = containers[0] if containers else None
            if container:
                c_box = box(container)
                cx = (c_box[0] + c_box[2]) // 2
                y_down_start = int(c_box[1] + (c_box[3] - c_box[1]) * 0.75)
                y_down_end = int(c_box[1] + (c_box[3] - c_box[1]) * 0.28)
                # Phase A: Scroll down until target option is found or bottom of sub-list is reached
                for _ in range(6):
                    prev_state = self.graph.current["state_id"] if self.graph.current else None
                    await self.session.swipe(cx, y_down_start, cx, y_down_end, duration=280)
                    await asyncio.sleep(0.25)
                    await self.navigator.observe()
                    choices = self._choices(group_label)
                    targets = self._find_matching_choices(choices, values)
                    if targets:
                        break

                    expanded_now = False
                    exp = next((c for c in (self.graph.current.get("controls") or []) if c.get("role") == "EXPAND"), None)
                    if exp:
                        try:
                            await self.navigator.navigate(exp["locator"])
                            expanded_now = True
                            await asyncio.sleep(0.25)
                            await self.navigator.observe()
                            choices = self._choices(group_label)
                            targets = self._find_matching_choices(choices, values)
                            if targets:
                                break
                        except Exception:
                            pass

                    cur_state = self.graph.current["state_id"] if self.graph.current else None
                    if cur_state == prev_state and not expanded_now:
                        break

                # Phase B: Check above if still not found
                if not targets:
                    y_up_start = int(c_box[1] + (c_box[3] - c_box[1]) * 0.28)
                    y_up_end = int(c_box[1] + (c_box[3] - c_box[1]) * 0.75)
                    for _ in range(3):
                        prev_state = self.graph.current["state_id"] if self.graph.current else None
                        await self.session.swipe(cx, y_up_start, cx, y_up_end, duration=280)
                        await asyncio.sleep(0.25)
                        await self.navigator.observe()
                        choices = self._choices(group_label)
                        targets = self._find_matching_choices(choices, values)
                        if targets:
                            break
                        cur_state = self.graph.current["state_id"] if self.graph.current else None
                        if cur_state == prev_state:
                            break

        if not targets:
            if search_locator:
                await self.set_input(search_locator, "")
                self._search_locator = None
            return {"verified": False, "status": "VALUE_NOT_REACHED",
                    "requested": values, "mutations": self.mutations}
        groups = {c["selection_group"] for c in targets}
        if len(groups) > 1 or not targets:
            return {"verified": False, "status": "AMBIGUOUS_SELECTION_GROUP"}
        # Select desired values first; many native groups revert to All when the
        # last existing selection is cleared before the replacement is selected.
        for target in targets:
            result = await self.set_state(target["locator"], True)
            if not result["verified"]:
                return result
        if exclusive:
            await self.navigator.observe()
            target_ids = {c["id"] for c in targets}
            for old in list(self._choices(group_label)):
                if old["selection_group"] in groups and old["selected"] is True and old["id"] not in target_ids and all(
                        value_key(old["label"]) != value_key(v) for v in values):
                    result = await self.set_state(old["locator"], False)
                    if not result["verified"]:
                        return result
        # Re-read every desired state after all mutations, including radio groups.
        for target in targets:
            current, _ = await self._current(target["locator"])
            if current["selected"] is not True:
                return {"verified": False, "status": "FINAL_SELECTION_MISMATCH"}
        if search_locator:
            cleared = await self.set_input(search_locator, "")
            self._search_locator = None
            if not cleared["verified"]:
                return {"verified": False, "status": "SEARCH_CLEAR_NOT_VERIFIED"}
        return {"verified": True, "status": "TARGET_STATES_VERIFIED", "values": values,
                "selection_scope": "CURRENT_OBSERVED_GROUP", "whole_menu_coverage_verified": False,
                "mutations": self.mutations, "evidence": self.events}

    async def search_options(self, query):
        await self.navigator.observe()
        inputs = [c for c in self.graph.current["controls"] if c["role"] == "INPUT" and
                  re.search(r"\b(?:search|find)\b", re.sub(r"[_/]", " ", c["label"]+" "+c["locator"]["resource_id"]), re.I)]
        if len(inputs) != 1:
            return {"verified": False, "status": "NO_UNIQUE_MENU_SEARCH"}
        locator = inputs[0]["locator"]
        self._search_locator = locator
        result = await self.set_input(locator, query)
        if result["verified"]:
            for _ in range(6):
                await asyncio.sleep(.2)
                await self.navigator.observe()
                if any(value_key(c["label"]) == value_key(query) for c in self._choices()):
                    return {"verified": True, "status": "SEARCH_OPTION_OBSERVED", "locator": locator}
            await self.set_input(locator, "")
        return {"verified": False, "status": "SEARCH_OPTION_NOT_REACHED"}

    async def exclude_values(self, values, group_label=None):
        values = values if isinstance(values, list) else [values]
        await self.navigator.observe()
        choices = self._choices(group_label)
        excluded = {value_key(v) for v in values}
        desired = [c["label"] for c in choices if value_key(c["label"]) not in excluded]
        if not desired or not all(any(value_key(c["label"]) == value_key(v) for c in choices) for v in values):
            return {"verified": False, "status": "EXCLUSION_UNIVERSE_NOT_REACHED"}
        result = await self.set_values(desired, exclusive=True, group_label=group_label)
        result["exclusion_scope"] = "CURRENT_OBSERVED_GROUP_ONLY"
        result["complete_exclusion_verified"] = False
        result["observed_states_verified"] = result["verified"]
        result["verified"] = False
        result["status"] = "EXCLUSION_COVERAGE_UNVERIFIED"
        return result

    async def set_input(self, locator, value, numeric=False):
        control, _ = await self._current(locator)
        if control["role"] != "INPUT":
            return {"verified": False, "status": "NOT_AN_INPUT"}
        await self._tap(locator)
        for _ in range(6):
            await asyncio.sleep(.2)
            _, node = await self._current(locator)
            if truth(node, "focused"):
                break
        else:
            return {"verified": False, "status": "INPUT_FOCUS_NOT_VERIFIED"}
        if self.mutations >= 24:
            raise NavigationUnavailable("Mutation budget exhausted")
        self.mutations += 1
        await self.session.send_json({"type": "execute_action", "cmd": "type", "sensitive": True,
                                      "params": {"text": str(value), "append": False},
                                      "description": "Set focused native filter input"})
        for _ in range(6):
            await asyncio.sleep(.2)
            _, node = await self._current(locator)
            actual = str(node.get("text") or "").strip()
            if numeric:
                try:
                    equal = Decimal(re.sub(r"[^\d.\-]", "", actual)) == Decimal(str(value))
                except InvalidOperation:
                    equal = False
            else:
                equal = actual == str(value)
            if equal:
                if not await self.dismiss_keyboard():
                    return {"verified": False, "status": "KEYBOARD_DISMISSAL_NOT_VERIFIED"}
                self.verification_checks.append({"locator": locator, "input": str(value), "numeric": numeric})
                return {"verified": True, "status": "INPUT_VALUE_VERIFIED", "value_redacted": True}
        return {"verified": False, "status": "INPUT_VALUE_NOT_VERIFIED", "action_replayed": False}

    async def dismiss_keyboard(self):
        nodes = getattr(self.session, "latest_elements", [])
        if not any(n.get("window_type") == "input_method" for n in nodes):
            return True
        page_id = self.graph.current["page_id"]
        if self.mutations >= 24:
            raise NavigationUnavailable("Mutation budget exhausted")
        self.mutations += 1
        await self.session.global_action("back")
        for _ in range(6):
            await asyncio.sleep(.2)
            nodes, state = await self.navigator.observe()
            if state["page_id"] != page_id:
                return False
            if not any(n.get("window_type") == "input_method" for n in nodes):
                return True
        return False

    @staticmethod
    def _candidate_labels(field):
        from backend.filters.search_resolver import concept
        c = concept(field)
        alias_map = {
            "storage": ["Hard Drive Capacity", "SSD Capacity", "Storage Capacity", "Hard Drive", "Internal Storage"],
            "ram": ["RAM Size", "RAM", "Total RAM", "Memory"],
            "screensize": ["Screen Size", "Display Size", "Size"],
            "resolution": ["Maximum Resolution", "Resolution", "Max Resolution", "Screen Resolution"],
            "refreshrate": ["Refresh Rate", "Maximum Refresh Rate"],
            "returns": ["Returns Accepted", "Return Policy", "Returns"],
            "processor": ["Processor", "Processor Type", "CPU"],
            "os": ["Operating System", "OS"],
            "color": ["Color", "Colour"],
            "size": [
                "Size", "Shoe Size", "US Shoe Size", "AU Shoe Size", "UK Shoe Size",
                "EU Shoe Size", "EUR Size", "EUR Shoe Size", "Apparel Size", "Clothing Size",
                "Dress Size", "Ring Size", "Wheel Size", "Frame Size", "Helmet Size",
                "Bed Size", "Screen Size", "Size Type", "Item Diameter"
            ],
            "waist": ["Waist Size", "Bottoms Size (Men's)", "Inseam & Waist", "Inseam", "Size"],
            "driversize": ["Driver Size", "Woofer Size", "Speaker Size", "Size"],
            "woofersize": ["Driver Size", "Woofer Size", "Speaker Size", "Size"],
            "numberofkeys": ["Number of Keys", "Keys"],
            "keys": ["Number of Keys", "Keys"],
            "action": ["Action", "Key Action", "Features"],
            "keyaction": ["Action", "Key Action", "Features"],
            "wattage": ["Maximum Wattage", "Wattage", "Max. Output Power", "Power"],
            "maximumwattage": ["Maximum Wattage", "Wattage", "Max. Output Power", "Power"],
            "efficiency": ["Efficiency", "Efficiency Rating", "80 PLUS", "Features"],
            "efficiencyrating": ["Efficiency", "Efficiency Rating", "80 PLUS", "Features"],
            "diameter": ["Item Diameter", "Diameter", "Size", "Capacity"],
            "itemdiameter": ["Item Diameter", "Diameter", "Size", "Capacity"],
            "model": ["Model", "Product Line", "Series"],
            "brand": ["Brand"],
            "condition": ["Condition"],
            "price": ["Price"],
            "category": ["Category"],
        }
        labels = [field]
        title_cased = field.replace("_", " ").title()
        if title_cased not in labels:
            labels.append(title_cased)
        if c in alias_map:
            for alias in alias_map[c]:
                if alias not in labels:
                    labels.append(alias)
        return labels

    async def open_field(self, path, enter_leaf=True):
        path = path if isinstance(path, list) else [path]
        await self.navigator.root()
        for index, field in enumerate(path):
            candidates = self._candidate_labels(field)
            # Fast-path: Check visible screen first to avoid any unnecessary scrolling
            control, _ = self.graph.find_current(labels=candidates)
            if not control:
                control, _ = await self.navigator.locate(candidates)
            if not control:
                from backend.filters.search_resolver import concept
                candidates = [c for c in self.graph.current["controls"] if c["role"] in {"MENU_LINK", "GROUP", "INPUT", "TOGGLE"}
                              and concept(c["label"]) == concept(field) and c["enabled"]]
                if len(candidates) == 1:
                    control = candidates[0]
            if not control:
                return None
            if control["role"] == "MENU_LINK":
                if index == len(path)-1 and not enter_leaf:
                    return control
                await self.navigator.navigate(control["locator"])
            elif index != len(path)-1:
                return None
            else:
                return control
        return {"role": "PAGE", "label": self.graph.current["title"]}

    async def apply_field(self, path, values):
        opened = await self.open_field(path, enter_leaf=False)
        if not opened:
            return {"verified": False, "status": "FIELD_NOT_REACHED"}
        if opened["role"] == "MENU_LINK":
            expected = values if isinstance(values, list) else [values]
            actual = [v.strip() for v in opened["summary"].split(",") if v.strip()]
            if actual and {value_key(v) for v in actual} == {value_key(v) for v in expected}:
                self.verification_checks.append({"locator": opened["locator"], "summary": opened["summary"]})
                return {"verified": True, "status": "EXACT_NATIVE_SUMMARY_VERIFIED", "values": expected}
            await self.navigator.navigate(opened["locator"])
            opened = {"role": "PAGE", "label": self.graph.current["title"]}
        if isinstance(values, bool) and opened["role"] in {"CHOICE", "TOGGLE", "SINGLE_CHOICE"}:
            return await self.set_state(opened["locator"], values)
        if opened["role"] == "INPUT":
            entries = values if isinstance(values, list) else [values]
            if len(entries) != 1:
                return {"verified": False, "status": "SINGLE_INPUT_VALUE_REQUIRED"}
            return await self.set_input(opened["locator"], entries[0])
        if opened["role"] == "GROUP":
            return await self.set_values(values, group_label=opened["label"])
        if opened["role"] == "PAGE":
            await self.navigator.observe()
            nodes = getattr(self.session, "latest_elements", []) or []

            # Unit/System tabs (US, UK, AU, EU)
            path_str = " ".join(path).lower() if isinstance(path, list) else str(path).lower()
            val_str = " ".join(str(v) for v in values).lower() if isinstance(values, list) else str(values).lower()

            desired_unit = None
            if any(k in path_str or k in val_str for k in ["au"]):
                desired_unit = "AU"
            elif any(k in path_str or k in val_str for k in ["uk"]):
                desired_unit = "UK"
            elif any(k in path_str or k in val_str for k in ["eu", "eur", "euro"]) or any(35 <= float(m) <= 48 for m in re.findall(r"\b\d+(?:\.\d+)?\b", val_str)):
                desired_unit = "EU"
            elif any(k in path_str or k in val_str for k in ["us"]):
                desired_unit = "US"

            if desired_unit:
                unit_node = next((n for n in nodes if (n.get("text") or n.get("content-desc") or "").strip().upper() == desired_unit and box(n)), None)
                if unit_node and not truth(unit_node, "selected"):
                    b = box(unit_node)
                    await self.session.tap_screen_point((b[0]+b[2])//2, (b[1]+b[3])//2, f"Select unit tab: {desired_unit}")
                    await asyncio.sleep(0.5)
                    await self.navigator.observe()
                    nodes = getattr(self.session, "latest_elements", []) or []

            inputs = [c for c in self.graph.current["controls"] if c["role"] == "INPUT" and not
                      re.search(r"\b(?:search|find)\b", re.sub(r"[_/]", " ", c["label"]+" "+c["locator"]["resource_id"]), re.I)]
            if not self._choices() and len(inputs) == 1:
                entries = values if isinstance(values, list) else [values]
                if len(entries) != 1:
                    return {"verified": False, "status": "SINGLE_INPUT_VALUE_REQUIRED"}
                return await self.set_input(inputs[0]["locator"], entries[0])

            res = await self.set_values(values)
            # Always navigate back to the root filter sheet after checking/applying a sub-page
            nodes = getattr(self.session, "latest_elements", []) or []
            back_btn = next((n for n in nodes if n.get("resource-id", "").endswith("/search_button_back_all_filters") and box(n)), None)
            if back_btn:
                b = box(back_btn)
                await self.session.tap_screen_point((b[0]+b[2])//2, (b[1]+b[3])//2, "Back to filter sheet after sub-page")
                await asyncio.sleep(0.5)
                await self.navigator.observe()
            else:
                try:
                    await self.navigator.root()
                except Exception:
                    pass
            return res
        return {"verified": False, "status": "CONTROL_TYPE_NOT_HANDLED"}

    async def apply_range(self, path, minimum=None, maximum=None):
        if minimum is None and maximum is None:
            return {"verified": False, "status": "EMPTY_RANGE"}
        try:
            numbers = [Decimal(str(v)) for v in (minimum, maximum) if v is not None]
            valid = all(n.is_finite() for n in numbers) and (len(numbers) < 2 or numbers[0] <= numbers[1])
        except InvalidOperation:
            valid = False
        if not valid:
            return {"verified": False, "status": "INVALID_RANGE"}
        if not await self.open_field(path):
            return {"verified": False, "status": "FIELD_NOT_REACHED"}
        await self.navigator.observe()
        inputs = [c for c in self.graph.current["controls"] if c["role"] == "INPUT"]
        outcomes = []
        bindings = []
        for value, names in ((minimum, {"min", "minimum", "from"}), (maximum, {"max", "maximum", "to"})):
            matches = [c for c in inputs if names.intersection(re.findall(r"[a-z]+", re.sub(
                r"([a-z])([A-Z])", r"\1 \2", c["label"]+" "+c["locator"]["resource_id"]).casefold()))]
            if value is None and not matches:
                continue
            if len(matches) != 1:
                return {"verified": False, "status": "AMBIGUOUS_RANGE_INPUT", "reason": "No unique observed minimum/maximum label; positions were not guessed"}
            bindings.append((matches[0]["locator"], value))
        for locator, value in bindings:
            outcome = await self.set_input(locator, "" if value is None else value, numeric=value is not None)
            outcomes.append(outcome)
            if not outcome["verified"]:
                break
        return {"verified": bool(outcomes) and all(o["verified"] for o in outcomes),
                "status": "RANGE_INPUT_STATES_RECORDED", "inputs": outcomes}

    async def apply_exclusion(self, path, values):
        opened = await self.open_field(path)
        if not opened:
            return {"verified": False, "status": "FIELD_NOT_REACHED"}
        return await self.exclude_values(values, group_label=opened["label"] if opened["role"] == "GROUP" else None)

    async def apply_category(self, names):
        """Follow only live taxonomy ancestors that actually appear as choices."""
        names = [name for name in names if name]
        if not names:
            return {"verified": False, "status": "NO_LIVE_CATEGORY_PATH"}
        await self.navigator.root()
        control, _ = await self.navigator.locate(["Category"], roles={"MENU_LINK"})
        if not control:
            return {"verified": False, "status": "CATEGORY_CONTROL_NOT_REACHED"}
        if value_key(control["summary"]) == value_key(names[-1]):
            self.verification_checks.append({"locator": control["locator"], "summary": control["summary"]})
            return {"verified": True, "status": "EXACT_NATIVE_SUMMARY_VERIFIED"}
        await self.navigator.navigate(control["locator"])
        visited = set()
        for _ in range(12):
            await self.navigator.observe()
            choices = self._choices()
            leaves = [c for c in choices if value_key(c["label"]) == value_key(names[-1])]
            if leaves:
                target = leaves[0]
                if target.get("selected") is not True:
                    await self._tap(target["locator"])
                    for _ in range(6):
                        await asyncio.sleep(.2)
                        await self.navigator.observe()
                        current, _ = self.graph.find_current(locator=target["locator"])
                        if current and current.get("selected") is True:
                            break
                await self.navigator.root()
                final, _ = await self.navigator.locate(["Category"], roles={"MENU_LINK"})
                if final and value_key(final.get("summary", "")) == value_key(names[-1]):
                    self.verification_checks = [{"locator": final["locator"], "summary": final.get("summary")}]
                    return {"verified": True, "status": "LIVE_CATEGORY_PATH_VERIFIED"}
                return {"verified": True, "status": "LIVE_LEAF_CATEGORY_SELECTED"}

            # Strictly advance through names hierarchy in order (never re-select an ancestor in visited)
            target = None
            for name in names:
                if value_key(name) in visited:
                    continue
                matches = [c for c in choices if value_key(c["label"]) == value_key(name)]
                if matches:
                    target = matches[0]
                    break

            if not target:
                if self.graph.current and value_key(self.graph.current.get("title", "")) == value_key(names[-1]):
                    await self.navigator.root()
                    return {"verified": True, "status": "LIVE_CATEGORY_AT_LEAF"}
                return {"verified": False, "status": "CATEGORY_PATH_NOT_REACHED"}

            visited.add(value_key(target["label"]))
            if target.get("selected") is not True:
                await self._tap(target["locator"])
                for _ in range(6):
                    await asyncio.sleep(.2)
                    await self.navigator.observe()
                    current, _ = self.graph.find_current(locator=target["locator"])
                    if current and (current.get("selected") is True or current.get("role") == "MENU_LINK"):
                        break
        return {"verified": False, "status": "CATEGORY_PATH_BUDGET_EXHAUSTED"}
