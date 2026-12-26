"""Session-local graph of observed native filter pages, controls and transitions."""
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections import OrderedDict, deque
from copy import deepcopy


def truth(node, key):
    return str(node.get(key, "false")).casefold() == "true"


def box(node):
    raw = node.get("bounds") or ""
    values = re.findall(r"-?\d+", raw) if isinstance(raw, str) else raw if isinstance(raw, (list, tuple)) else []
    try:
        result = tuple(int(v) for v in values[:4])
    except (TypeError, ValueError):
        return None
    return result if len(result) == 4 and result[2] > result[0] and result[3] > result[1] else None


def label(node):
    # Input contents may be private and are not reusable locator text.
    if truth(node, "password") or truth(node, "editable") or "edittext" in node.get("class", "").casefold():
        return node.get("hint") or ""
    return (node.get("text") or node.get("content-desc") or "").strip()


def normalized(text):
    return re.sub(r"\s*\([\d,]+\)\s*$", "", str(text).strip()).casefold()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:20]


def contains(outer, inner):
    return outer and inner and outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def signature(node):
    return tuple(str(node.get(key, "")) for key in ("resource-id", "text", "content-desc", "class", "bounds"))


class NativeMenuGraph:
    MAX_PAGES = 48
    MAX_STATES = 128
    MAX_EDGES = 256

    def __init__(self, context):
        self.context = deepcopy(context)
        self.pages = OrderedDict()
        self.states = OrderedDict()
        self.edges = []
        self.current = None
        self.observations = 0
        self._matches = {}

    def _parents(self, nodes, xml):
        """Use actual XML ancestry when available; identify geometric inference."""
        mapping = {}
        indexed = {signature(n): i for i, n in enumerate(nodes)}
        if xml and len(xml) <= 2_000_000:
            try:
                root = ET.fromstring(xml)
                def visit(element, chain):
                    index = indexed.get(signature(element.attrib))
                    if index is not None:
                        candidates = [i for i in chain if truth(nodes[i], "clickable")]
                        if truth(nodes[index], "clickable"):
                            candidates.append(index)
                        if candidates:
                            mapping[index] = (candidates[-1], "XML_ANCESTRY")
                    next_chain = chain + ([index] if index is not None else [])
                    for child in element:
                        visit(child, next_chain)
                visit(root, [])
            except (ET.ParseError, RecursionError, TypeError):
                pass
        for i, node in enumerate(nodes):
            if i in mapping:
                continue
            bounds = box(node)
            candidates = [(j, box(parent)) for j, parent in enumerate(nodes)
                          if truth(parent, "clickable") and contains(box(parent), bounds)]
            if candidates:
                index, _ = min(candidates, key=lambda p: (p[1][2]-p[1][0])*(p[1][3]-p[1][1]))
                mapping[i] = (index, "BOUNDS_CONTAINMENT")
        return mapping

    def observe(self, raw_nodes, revision, xml=None):
        self.observations += 1
        # Prefer the top eBay window, so an underlying filter sheet behind a
        # dialog is not treated as the currently actionable screen.
        groups = []
        current_group = None
        for node in raw_nodes:
            if "window_id" in node:
                current_group = {"layer": node.get("window_layer", 0), "nodes": []}
                groups.append(current_group)
            if current_group is not None:
                current_group["nodes"].append(node)
        app_groups = [g for g in groups if any((n.get("package") or n.get("package-name")) == "com.ebay.mobile" for n in g["nodes"])]
        scope = max(app_groups, key=lambda g: g["layer"])["nodes"] if app_groups else raw_nodes
        nodes = [n for n in scope if (n.get("package") or n.get("package-name")) == "com.ebay.mobile"
                 and str(n.get("visible-to-user", "true")).casefold() != "false" and box(n)]
        headers = [n for n in nodes if n.get("resource-id", "").endswith("/search_textview_filter_title")]
        header = min(headers, key=lambda n: box(n)[1], default=None)
        suffixes = {n.get("resource-id", "").rsplit("/", 1)[-1] for n in nodes}
        if "button_close" in suffixes and "button_reset" in suffixes:
            kind = "FILTER_ROOT"
        elif "search_button_back_all_filters" in suffixes:
            kind = "FILTER_SUBMENU"
        elif "save_search" in suffixes or any(re.fullmatch(r"filters?(?:\s*\([\d,]+\))?", label(n), re.I) for n in nodes):
            kind = "RESULTS"
        else:
            kind = "UNKNOWN"
        title = label(header) if header and kind.startswith("FILTER_") else kind
        page_id = fingerprint((kind, normalized(title)))
        parents = self._parents(nodes, xml)
        controls = {}
        matches = {}
        seen = set()
        containers = []
        for i, node in enumerate(nodes):
            bounds = box(node)
            if truth(node, "scrollable"):
                containers.append({"resource_id": node.get("resource-id", ""), "class": node.get("class", ""),
                                   "navigation_implemented": False})
            if node is header or bounds[2]-bounds[0] < 12 or bounds[3]-bounds[1] < 12:
                continue  # A one-pixel clipped row is not a safe touch target.
            caption = label(node)
            if not caption and (truth(node, "editable") or "edittext" in node.get("class", "").casefold()):
                caption = node.get("resource-id", "").rsplit("/", 1)[-1] or "input"
            if not caption:
                continue
            parent_index, relation = parents.get(i, (i, "SELF"))
            parent = nodes[parent_index]
            checkables = [n for n in nodes if truth(n, "checkable") and contains(box(parent), box(n))]
            checkable = node if truth(node, "checkable") else checkables[0] if len(checkables) == 1 else None
            rid = node.get("resource-id", "").rsplit("/", 1)[-1]
            if rid in {"text_subtitle", "text_result_count", "subtitle"} and not truth(node, "clickable"):
                continue
            node_class = node.get("class", "").casefold()
            role = "ACTION"
            if rid == "button_reset":
                role = "RESET"
            elif rid == "button_close":
                role = "CLOSE"
            elif rid == "search_button_back_all_filters":
                role = "BACK"
            elif rid in {"call_to_action_button", "button_see_results", "btn_show_results", "show_results", "apply_button", "button_apply", "btn_apply"} or re.search(r"^(?:see|show)\s+[\d,+]+\s*(?:results?|items?)|^(?:see\s+results?|show\s+results?|apply)$", caption, re.I):
                role = "COMMIT"
            elif kind == "RESULTS" and re.fullmatch(r"filters?(?:\s*\([\d,]+\))?", caption, re.I):
                role = "OPEN_FILTERS"
            elif kind == "RESULTS" and (
                (rid == "textview_item_title" and ("popular filters" in node.get("content-desc", "").casefold() or "shop by" in node.get("content-desc", "").casefold())) or
                (rid in {"filter_pill", "pill"} and not kind.startswith("FILTER_")) or
                (rid == "textview_item_title" and any(re.search(r"popular\s+filter", label(h), re.I) for h in nodes if box(h) and abs(box(h)[1]-bounds[1]) < 220))
            ):
                role = "POPULAR_OPTION"
            elif (
                normalized(caption) in {"show more", "+ show more", "see all", "more options", "see more", "view all", "show all"} or
                bool(re.search(r"^(?:\+\s*\d*\s*more|\+\s*more|see\s+all|see\s+more|show\s+more|show\s+all|view\s+more|view\s+all)", normalized(caption), re.I)) or
                any(k in rid for k in ["button_show_more", "show_more", "see_all", "expand_button", "more_button"])
            ):
                role = "EXPAND"
            elif "edittext" in node_class or truth(node, "editable"):
                role = "INPUT"
            elif checkable is not None or rid == "filter_pill":
                role = ("TOGGLE" if "switch" in (checkable or node).get("class", "").casefold() else
                        "SINGLE_CHOICE" if "radio" in (checkable or node).get("class", "").casefold() else "CHOICE")
            elif rid == "title" and truth(parent, "clickable") and not checkables and kind.startswith("FILTER_"):
                inline_choices = [n for n in nodes if n.get("resource-id", "").endswith("/filter_pill") and contains(box(parent), box(n))]
                role = "GROUP" if inline_choices else "MENU_LINK"
            elif not truth(node, "clickable") and not truth(parent, "clickable"):
                continue
            if kind == "UNKNOWN" or (kind == "RESULTS" and role not in {"OPEN_FILTERS", "POPULAR_OPTION"}):
                continue
            if role == "ACTION" and not truth(node, "clickable"):
                continue  # Descriptions/counts inside a row are not extra actions.
            # Collapse a labelled child and its clickable wrapper for Show more.
            effect = (parent_index, normalized(caption), role)
            if effect in seen:
                continue
            seen.add(effect)
            locator = {"label": normalized(caption), "resource_id": node.get("resource-id", ""), "role": role,
                       "parent_class": parent.get("class", ""), "parent_resource_id": parent.get("resource-id", "")}
            control_id = fingerprint((page_id, locator))
            state_node = checkable or node
            selected = ((truth(state_node, "checked") or truth(state_node, "selected"))
                        if checkable is not None or rid == "filter_pill" else None)
            value_nodes = [n for n in nodes if n.get("resource-id", "").endswith("/subtitle") and
                           contains(box(parent), box(n))]
            summary = " ".join(label(n) for n in value_nodes) if role == "MENU_LINK" else ""
            group_label = title
            group_key = page_id
            if kind == "FILTER_ROOT" and role in {"CHOICE", "SINGLE_CHOICE", "TOGGLE"}:
                holders = [n for n in nodes if truth(n, "scrollable") and contains(box(n), bounds)]
                holder = min(holders, key=lambda n: (box(n)[2]-box(n)[0])*(box(n)[3]-box(n)[1]), default=parent)
                headings = [n for n in nodes if n.get("resource-id", "").endswith("/title") and
                            box(n)[1] <= box(holder)[1] and label(n)]
                heading = max(headings, key=lambda n: box(n)[1], default=None)
                group_label = label(heading) if heading else caption
                group_key = fingerprint((page_id, holder.get("resource-id", ""), normalized(group_label)))
            control = {"id": control_id, "locator": locator, "label": caption, "role": role,
                       "enabled": (str(node.get("enabled", "true")).casefold() != "false" and
                                   str(parent.get("enabled", "true")).casefold() != "false"),
                       "selected": selected, "summary": summary, "parent_relation_source": relation,
                       "selection_group": group_key, "group_label": group_label,
                       "last_seen_revision": revision, "requires_fresh_observation": True}
            controls[control_id] = control
            matches.setdefault(control_id, []).append(node)
        viewport = fingerprint([(key, value["selected"], value["summary"]) for key, value in sorted(controls.items())])
        state_id = fingerprint((page_id, viewport))
        current = {"page_id": page_id, "state_id": state_id, "kind": kind, "title": title,
                   "revision": revision, "controls": list(controls.values()), "scroll_containers": containers,
                   "coverage": "VISIBLE_VIEWPORT_ONLY", "exhaustive": False}
        page = self.pages.setdefault(page_id, {"id": page_id, "kind": kind, "title": title, "controls": {}})
        page["controls"].update(controls)
        self.pages.move_to_end(page_id)
        self.states[state_id] = deepcopy(current)
        self.states.move_to_end(state_id)
        self.current = current
        self._matches = matches
        while len(self.pages) > self.MAX_PAGES:
            self.pages.popitem(last=False)
        while len(self.states) > self.MAX_STATES:
            self.states.popitem(last=False)
        self.edges = [e for e in self.edges if e["from_state"] in self.states and e["to_state"] in self.states][-self.MAX_EDGES:]
        return current

    def find_current(self, labels=None, locator=None, roles=None):
        candidates = []
        for control in (self.current or {}).get("controls", []):
            if roles and control["role"] not in roles:
                continue
            if labels is not None and normalized(control["label"]) not in {normalized(v) for v in labels}:
                continue
            if locator and any(control["locator"].get(k) != v for k, v in locator.items()):
                continue
            if control["enabled"]:
                candidates.append(control)
        if len(candidates) != 1:
            return None, None
        nodes = self._matches.get(candidates[0]["id"], [])
        return (candidates[0], nodes[0]) if len(nodes) == 1 else (None, None)

    def control_for_node(self, node):
        matches = [c for c in (self.current or {}).get("controls", [])
                   if any(signature(n) == signature(node) for n in self._matches.get(c["id"], []))]
        return matches[0] if len(matches) == 1 else None

    def summary(self):
        return {"context": deepcopy(self.context), "page_count": len(self.pages), "state_count": len(self.states),
                "observed_transitions": len(self.edges), "coverage": "OBSERVED_PAGES_AND_VIEWPORTS_ONLY",
                "exhaustive": False, "current_page": (self.current or {}).get("title")}

    def transition(self, source, target, control):
        if source["state_id"] == target["state_id"] or target["kind"] == "UNKNOWN":
            return False
        edge = {"from_state": source["state_id"], "to_state": target["state_id"],
                "source_page": source["page_id"], "target_page": target["page_id"],
                "locator": deepcopy(control["locator"]), "target_kind": target["kind"], "target_title": target["title"],
                "verified_revision": target["revision"], "status": "OBSERVED_TRANSITION",
                "requires_revalidation": True}
        if edge not in self.edges:
            self.edges.append(edge)
        self.edges = self.edges[-self.MAX_EDGES:]
        return True

    def route_to(self, labels):
        """Return an observed route only. Never invent a missing parent/menu edge."""
        if not self.current:
            return None
        queue = deque([(self.current["state_id"], [])])
        visited = set()
        while queue:
            state_id, route = queue.popleft()
            if state_id in visited:
                continue
            visited.add(state_id)
            state = self.states.get(state_id, {})
            if any(normalized(c["label"]) in {normalized(v) for v in labels} for c in state.get("controls", [])):
                return route
            for edge in self.edges:
                if edge["from_state"] == state_id:
                    queue.append((edge["to_state"], route+[edge]))
        return None

    def export(self):
        pages = []
        for page in self.pages.values():
            pages.append({**page, "controls": list(page["controls"].values())})
        return {"schema_version": 1, "context": deepcopy(self.context), "cache_scope": "SESSION_INTENT",
                "coverage": "OBSERVED_PAGES_AND_VIEWPORTS_ONLY", "exhaustive": False,
                "observations": self.observations, "pages": deepcopy(pages),
                "states": deepcopy(list(self.states.values())), "edges": deepcopy(self.edges),
                "current": deepcopy(self.current)}
