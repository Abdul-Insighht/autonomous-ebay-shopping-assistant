"""Bounded navigation using freshly revalidated controls and observed graph edges."""
import asyncio
from copy import deepcopy

from backend.filters.native_menu_graph import box, normalized


NAVIGATION_ROLES = {"MENU_LINK", "OPEN_FILTERS", "BACK", "CLOSE", "EXPAND"}


class NavigationUnavailable(RuntimeError):
    pass


class NativeMenuNavigator:
    def __init__(self, session, max_actions=24, max_observations=96):
        self.session = session
        self.graph = session.ensure_native_menu_graph()
        self.max_actions = max_actions
        self.max_observations = max_observations
        self.actions = 0
        self.observations = 0
        self.visited_expansions = set()
        self.outcomes = []

    async def observe(self):
        if self.observations >= self.max_observations:
            raise NavigationUnavailable("Observation budget exhausted")
        self.observations += 1
        nodes = await self.session.get_fresh_elements(max_wait=3)
        if self.session.ensure_native_menu_graph() is not self.graph:
            raise NavigationUnavailable("Query/device context changed during navigation")
        # get_fresh_elements normally records this frame; support callers that
        # provide an observation implementation independently of MobileSession.
        if self.graph.current is None:
            self.graph.observe(nodes, self.session.screen_revision)
        return nodes, deepcopy(self.graph.current)

    async def navigate(self, locator, expected=None):
        if locator.get("role") not in NAVIGATION_ROLES:
            raise NavigationUnavailable("Discovery does not select filter values or submit forms")
        await self.observe()
        control, node = self.graph.find_current(locator=locator, roles=NAVIGATION_ROLES)
        if control is None or node is None:
            raise NavigationUnavailable("Navigation control missing, disabled or ambiguous in fresh observation")
        if self.actions >= self.max_actions:
            raise NavigationUnavailable("Navigation action budget exhausted")
        before = deepcopy(self.graph.current)
        role = control["role"]
        expansion = (before["state_id"], control["id"])
        if role == "EXPAND" and expansion in self.visited_expansions:
            raise NavigationUnavailable("Expansion already attempted in this viewport")
        self.visited_expansions.add(expansion)
        bounds = box(node)
        if not bounds or bounds[2]-bounds[0] < 12 or bounds[3]-bounds[1] < 12:
            raise NavigationUnavailable("Navigation control has no usable current bounds")
        self.actions += 1
        # The point comes from this exact unique accessibility match. Routes
        # contain semantic locators only; coordinates are never saved or replayed.
        await self.session.tap_screen_point((bounds[0]+bounds[2])//2, (bounds[1]+bounds[3])//2,
                                            "Navigate native filters: " + control["label"])
        for _ in range(8):
            await asyncio.sleep(.2)
            _, after = await self.observe()
            if after["kind"] == "UNKNOWN" or after["state_id"] == before["state_id"]:
                continue
            valid = ((role == "OPEN_FILTERS" and after["kind"] == "FILTER_ROOT") or
                     (role == "CLOSE" and after["kind"] == "RESULTS") or
                     (role == "BACK" and after["kind"] in {"FILTER_ROOT", "FILTER_SUBMENU"}) or
                     (role == "MENU_LINK" and after["kind"] == "FILTER_SUBMENU") or
                     (role == "EXPAND" and after["page_id"] == before["page_id"]))
            if expected:
                valid = valid and after["kind"] == expected["target_kind"] and normalized(after["title"]) == normalized(expected["target_title"])
            if valid:
                self.graph.transition(before, after, control)
                return after
        raise NavigationUnavailable("No verified destination after navigation; action was not replayed")

    async def root(self):
        await self.observe()
        deadline = asyncio.get_running_loop().time() + 10
        while self.graph.current["kind"] == "UNKNOWN" and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(.25)
            await self.observe()
        if self.graph.current["kind"] == "RESULTS":
            control, _ = self.graph.find_current(roles={"OPEN_FILTERS"})
            if not control:
                raise NavigationUnavailable("No unique visible Filter control")
            await self.navigate(control["locator"])
        for _ in range(4):
            if self.graph.current["kind"] == "FILTER_ROOT":
                return
            control, _ = self.graph.find_current(roles={"BACK"})
            if not control:
                break
            await self.navigate(control["locator"])
            if self.graph.current and self.graph.current["kind"] == "FILTER_ROOT":
                return
        raise NavigationUnavailable("Could not reach main filter page through observed controls")

    async def locate(self, labels, roles=None):
        await self.observe()
        control, node = self.graph.find_current(labels=labels, roles=roles)
        if control:
            return control, node

        page_id = self.graph.current["page_id"]
        page = self.graph.pages.get(page_id, {})
        norm_labels = {normalized(v) for v in labels}

        def _is_known_in_page():
            return any(
                normalized(c["label"]) in norm_labels and (not roles or c["role"] in roles)
                for c in (page.get("controls") or {}).values()
            )

        # If this filter page was already swept from top to bottom and the requested
        # label was never seen anywhere on the page, do NOT scroll again!
        if page.get("swept_to_bottom") and not _is_known_in_page():
            return None, None

        # Follow only previously observed edges, with new matching and destination
        # verification on every step. A stale path fails rather than using old bounds.
        route = self.graph.route_to(labels)
        if route:
            for edge in route[:8]:
                await self.navigate(edge["locator"], expected=edge)
            control, node = self.graph.find_current(labels=labels, roles=roles)
            if control:
                return control, node

        control, _ = self.graph.find_current(roles={"EXPAND"})
        if control:
            try:
                await self.navigate(control["locator"])
                page["expanded"] = True
                matched, node = self.graph.find_current(labels=labels, roles=roles)
                if matched:
                    return matched, node
            except Exception:
                pass

        # Single-pass scroll for off-screen filter controls
        nodes = getattr(self.session, "latest_elements", [])
        if not nodes:
            nodes, _ = await self.observe()
        containers = [n for n in nodes if str(n.get("scrollable", "false")).lower() == "true" and box(n) and (box(n)[3]-box(n)[1]) > 180]
        container = containers[0] if containers else None
        if container and hasattr(self.session, "swipe"):
            c_box = box(container)
            cx = (c_box[0] + c_box[2]) // 2
            y_start = int(c_box[1] + (c_box[3] - c_box[1]) * 0.75)
            y_end = int(c_box[1] + (c_box[3] - c_box[1]) * 0.28)
            y_up_start = int(c_box[1] + (c_box[3] - c_box[1]) * 0.28)
            y_up_end = int(c_box[1] + (c_box[3] - c_box[1]) * 0.75)

            cur_controls = (self.graph.current or {}).get("controls") or []
            cur_labels = {normalized(c["label"]) for c in cur_controls}
            at_bottom = ("show less" in cur_labels) or bool(page.get("at_bottom"))

            # Phase 1: If not at the bottom, perform 1 single downward sweep until found or bottom reached
            if not at_bottom and not page.get("swept_to_bottom"):
                for _ in range(5):
                    prev_state = self.graph.current["state_id"] if self.graph.current else None
                    await self.session.swipe(cx, y_start, cx, y_end, duration=280)
                    await asyncio.sleep(0.25)
                    await self.observe()
                    control, node = self.graph.find_current(labels=labels, roles=roles)
                    if control:
                        return control, node

                    expanded_now = False
                    exp_ctrl, _ = self.graph.find_current(roles={"EXPAND"})
                    if exp_ctrl:
                        try:
                            await self.navigate(exp_ctrl["locator"])
                            page["expanded"] = True
                            expanded_now = True
                            control, node = self.graph.find_current(labels=labels, roles=roles)
                            if control:
                                return control, node
                        except Exception:
                            pass

                    cur_controls = (self.graph.current or {}).get("controls") or []
                    cur_labels = {normalized(c["label"]) for c in cur_controls}
                    cur_state = self.graph.current["state_id"] if self.graph.current else None
                    if ("show less" in cur_labels) or (cur_state == prev_state and not expanded_now):
                        page["swept_to_bottom"] = True
                        page["at_bottom"] = True
                        break
                else:
                    page["swept_to_bottom"] = True
                    page["at_bottom"] = True

            # Phase 2: ONLY scroll UP if the control was actually observed on this page above our current position!
            if _is_known_in_page():
                for _ in range(4):
                    prev_state = self.graph.current["state_id"] if self.graph.current else None
                    await self.session.swipe(cx, y_up_start, cx, y_up_end, duration=280)
                    await asyncio.sleep(0.25)
                    await self.observe()
                    page["at_bottom"] = False
                    control, node = self.graph.find_current(labels=labels, roles=roles)
                    if control:
                        return control, node
                    cur_state = self.graph.current["state_id"] if self.graph.current else None
                    if cur_state == prev_state:
                        break

        return None, None

    async def discover(self, targets):
        await self.observe()
        initial_kind = self.graph.current["kind"]
        outcomes = self.outcomes
        await self.root()
        for target in targets:
            path = target if isinstance(target, list) else [target]
            await self.root()
            reached = []
            for part in path:
                control, _ = await self.locate([part])
                if not control:
                    outcomes.append({"requested_path": path, "status": "NOT_REACHED",
                                     "reached": reached, "reason": "Control not reached through observed paths and visible expansion"})
                    break
                reached.append(control["label"])
                if control["role"] != "MENU_LINK":
                    outcomes.append({"requested_path": path, "status": "OBSERVED_LEAF" if len(reached)==len(path) else "NOT_NAVIGABLE",
                                     "role": control["role"], "reached": reached})
                    break
                await self.navigate(control["locator"])
            else:
                outcomes.append({"requested_path": path, "status": "PAGE_OBSERVED", "reached": reached,
                                  "page": self.graph.current["title"]})
        await self.root()
        if initial_kind == "RESULTS":
            control, _ = self.graph.find_current(roles={"CLOSE"})
            if control:
                await self.navigate(control["locator"])
        return {"status": "OBSERVED", "targets": outcomes, "actions": self.actions,
                "observations": self.observations, "graph": self.graph.export(),
                "coverage": "OBSERVED_PAGES_AND_VIEWPORTS_ONLY", "exhaustive": False}
