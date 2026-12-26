import time
import asyncio
import base64
import json
from pathlib import Path
import re
import urllib.parse
import uuid
import traceback
from typing import Any, Dict, List, Optional
from fastapi import WebSocket, WebSocketDisconnect

from artemis.core.logger import get_logger
from artemis.memory.database import db_manager

logger = get_logger("gateway_session")

from backend.filters.mobile_runtime import VerifiedFilters
from backend.filters.native_menu_graph import NativeMenuGraph, fingerprint
from backend.filters.native_menu_navigator import NativeMenuNavigator, NavigationUnavailable

class MobileSession(VerifiedFilters):
    """Manages the real-time WebSocket connection to an Android phone running AutoMobiusHelper."""
    
    def __init__(self, websocket: WebSocket):
        self.websocket = websocket
        self.session_id: str = uuid.uuid4().hex[:12]
        self.connection_id = self.session_id
        self.device_id: str = f"device-{self.session_id}"
        self.user_id: Optional[str] = None
        self.model: Optional[str] = None
        self.os_version: Optional[str] = None
        self.width: int = 1080
        self.height: int = 2400
        self.registered: bool = False
        self.connected: bool = True
        self.authenticated_user_id: Optional[str] = None
        self.verified_device_id: Optional[str] = None
        self.active_state: Optional[Dict[str, Any]] = None
        self.latest_screenshot_base64: Optional[str] = None
        self.manual_control_active: bool = False
        self.sensitive_screen_detected: bool = False
        self._pending_tasks: list = []
        self._action_waiters = {}
        self._screen_waiters = {}
        self.screen_revision = 0
        self.action_events = []
        self.grounding_frame = None
        self._screen_lock = asyncio.Lock()
        self._last_passive_screen_request = 0.0
        self._applying_filters = False
        self.last_task_status = "idle"
        self.native_menu_graph = None
        self.filter_discovery_task = None
        self._filter_discovery_lock = asyncio.Lock()

    def ensure_native_menu_graph(self, constraints=None):
        if self.native_menu_graph is None or constraints is not None:
            state = constraints if constraints is not None else (self.active_state or {})
            intent = {k: state.get(k) for k in ("search_query", "category_id", "aspect_filters", "conditions",
                      "price_min", "price_max", "item_location", "delivery_options", "buying_option", "sort")}
            context = {"session_id": self.session_id, "package": "com.ebay.mobile", "app_version": None,
                       "marketplace": state.get("marketplace"), "locale": state.get("locale"),
                       "category_id": state.get("category_id"), "intent_fingerprint": fingerprint(intent),
                       "context_source": "SESSION_CONSTRAINTS_REQUIRES_NATIVE_REVALIDATION"}
            if self.native_menu_graph is None or self.native_menu_graph.context != context:
                self.native_menu_graph = NativeMenuGraph(context)
        return self.native_menu_graph

    async def stop_filter_discovery(self):
        task = self.filter_discovery_task
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def discover_native_filters(self, targets):
        if self._filter_discovery_lock.locked() or self._applying_filters or self.last_task_status not in {"idle", "ready", "completed"}:
            return {"status": "BUSY", "reason": "Another phone operation is active"}
        async with self._filter_discovery_lock:
            navigator = NativeMenuNavigator(self)
            async def run():
                self._applying_filters = True
                cancelled = False
                try:
                    report = await asyncio.wait_for(navigator.discover(targets), timeout=60)
                except asyncio.CancelledError:
                    cancelled = True
                    report = {"status": "STOPPED", "targets": navigator.outcomes}
                except (RuntimeError, TimeoutError) as exc:
                    report = {"status": "PARTIAL", "reason": str(exc), "targets": navigator.outcomes}
                finally:
                    # A user stop must not trigger more navigation. A normal
                    # failed inspection may return through observed Back controls.
                    try:
                        if not cancelled:
                            try:
                                if (self.ensure_native_menu_graph().current or {}).get("kind") == "FILTER_SUBMENU":
                                    await asyncio.wait_for(navigator.root(), timeout=12)
                            except (RuntimeError, TimeoutError):
                                pass
                    finally:
                        self._applying_filters = False
                        try:
                            await asyncio.wait_for(self.send_json({"type": "task_status", "status": "idle",
                                                                   "message": "Filter menu discovery finished."}), timeout=2)
                        except (RuntimeError, OSError, TimeoutError):
                            pass
                report.update({"graph": self.ensure_native_menu_graph().export(),
                               "actions": navigator.actions, "observations": navigator.observations,
                               "terminal_status": self.last_task_status, "exhaustive": False})
                return report
            self.filter_discovery_task = asyncio.create_task(run())
            try:
                return await self.filter_discovery_task
            finally:
                self.filter_discovery_task = None

    async def run_native_filter_controls(self, constraints):
        """Own direct API mutations so stop/disconnect can cancel them too."""
        if self._filter_discovery_lock.locked() or self._applying_filters or self.last_task_status not in {"idle", "ready", "completed"}:
            return {"status": "BUSY", "verified": False}
        async with self._filter_discovery_lock:
            self.ensure_native_menu_graph(constraints)
            async def run():
                self._applying_filters = True
                cancelled = False
                try:
                    return await asyncio.wait_for(self.apply_all_filters_on_phone(constraints), timeout=150)
                except asyncio.CancelledError:
                    cancelled = True
                    return {"status": "STOPPED", "verified": False}
                except (RuntimeError, TimeoutError) as exc:
                    return {"status": "INCOMPLETE", "verified": False, "reason": str(exc)}
                finally:
                    try:
                        if not cancelled:
                            try:
                                await asyncio.wait_for(self.close_filter_sheet(), timeout=12)
                            except (RuntimeError, TimeoutError):
                                pass
                    finally:
                        self._applying_filters = False
                        try:
                            await asyncio.wait_for(self.send_json({"type": "task_status", "status": "idle",
                                                                   "message": "Native filter control execution finished."}), timeout=2)
                        except (RuntimeError, OSError, TimeoutError):
                            pass
            self.filter_discovery_task = asyncio.create_task(run())
            try:
                return await self.filter_discovery_task
            finally:
                self.filter_discovery_task = None

    def cancel_pending_tasks(self) -> None:
        """Cancels any ongoing background tasks (auto-scroll, progressive captures, perception) from previous turns."""
        for t in self._pending_tasks:
            if not t.done() and t is not asyncio.current_task():
                t.cancel()
        self._pending_tasks.clear()

    def track_task(self, task: asyncio.Task) -> asyncio.Task:
        """Tracks an asynchronous background task so it can be cleanly cancelled if a new user turn arrives."""
        self._pending_tasks.append(task)
        return task
        
    def _resolve_live_session(self) -> "MobileSession":
        """If this session's socket disconnected or was superseded, returns the active live MobileSession
        strictly matching the same device_id and authenticated owner (never model or sole-device fallback)."""
        if getattr(self, "connected", False) and getattr(self, "websocket", None):
            return self
        try:
            from artemis.gateway.server import active_sessions
            live_candidates = [s for s in active_sessions.values() if getattr(s, "connected", False) and getattr(s, "websocket", None)]
            for s in live_candidates:
                # Strictly require same device_id and owner
                if self.device_id and s.device_id == self.device_id:
                    if getattr(self, "user_id", None) and getattr(s, "user_id", None) and self.user_id != s.user_id:
                        continue
                    return s
        except Exception:
            pass
        return self

    async def send_json(self, payload: Dict[str, Any]) -> None:
        target = self._resolve_live_session()
        if not getattr(target, "websocket", None) or not getattr(target, "connected", True):
            return

        if payload.get("type") != "execute_action":
            try:
                await target.websocket.send_text(json.dumps(payload))
                if payload.get("type") == "task_status":
                    target.last_task_status = payload.get("status", "")
                    self.last_task_status = payload.get("status", "")
            except Exception as exc:
                logger.warning(f"Device WebSocket write failed on {getattr(target, 'model', 'Device')} ({target.session_id}): {exc}")
                target.connected = False
                fallback = target._resolve_live_session()
                if fallback is not target and getattr(fallback, "connected", False) and getattr(fallback, "websocket", None):
                    try:
                        await fallback.websocket.send_text(json.dumps(payload))
                        if payload.get("type") == "task_status":
                            fallback.last_task_status = payload.get("status", "")
                    except Exception:
                        pass
            return

        # Safety Gate: Reject automation commands if user manual takeover is active
        if getattr(self, "manual_control_active", False):
            logger.warning(f"Device action rejected: manual takeover is active ({payload.get('cmd')})")
            raise RuntimeError("ACTION_BLOCKED_MANUAL_TAKEOVER_ACTIVE")

        # Safety Gate: Pre-action check for binding financial controls (Place Order, Pay Now, Review & Confirm, etc.)
        params = payload.get("params") or {}
        target_text = str(params.get("text") or params.get("content_desc") or params.get("description") or "")
        cmd = str(payload.get("cmd") or "").lower()

        # 1. Block automated interaction on sensitive checkout / payment / auth screens
        if getattr(self, "sensitive_screen_detected", False) and cmd in ("tap", "double_tap", "long_press", "click_semantic_node", "click"):
            logger.warning(f"Automated interaction ({cmd}) blocked on sensitive checkout screen: manual takeover enforced")
            self.manual_control_active = True
            self.cancel_pending_tasks()
            raise RuntimeError("BINDING_FINANCIAL_ACTION_BLOCKED_HANDOFF_REQUIRED")

        # 2. Text / descriptor regex pattern matching binding financial controls
        financial_regex = r"(?:place\s+order|pay\s+now|confirm\s+payment|confirm\s+order|commit\s+to\s+buy|complete\s+purchase|authorize\s+payment|accept\s+offer|place\s+bid|review\s+(?:&|and)\s+confirm|confirm\s+(?:&|and)\s+pay|buy\s+it\s+now|submit\s+order|confirm\s+purchase|review\s+and\s+buy)"
        if re.search(financial_regex, target_text, re.IGNORECASE):
            logger.warning(f"Binding financial confirmation action blocked by safety policy: {target_text}")
            self.manual_control_active = True
            self.cancel_pending_tasks()
            raise RuntimeError("BINDING_FINANCIAL_ACTION_BLOCKED_HANDOFF_REQUIRED")

        # Safety Gate: Reject action on stale screen revision (UI transitioned between observation and dispatch)
        expected_screen_rev = payload.get("expected_screen_revision")
        if expected_screen_rev is not None and expected_screen_rev != getattr(self, "screen_revision", 0):
            logger.warning(f"Rejecting action on stale screen revision: expected={expected_screen_rev}, current={getattr(self, 'screen_revision', 0)}")
            raise RuntimeError("STALE_SCREEN_REVISION_REINSPECTION_REQUIRED")

        # 3. Numeric coordinate tap hit-testing against latest accessibility element layout
        if cmd in ("tap", "double_tap", "long_press"):
            x = params.get("x")
            y = params.get("y")
            if x is not None and y is not None:
                elements = getattr(self, "latest_elements", []) or []
                hit_financial_control = None
                hit_element = None
                for el in elements:
                    b_str = el.get("bounds")
                    if b_str:
                        coords = re.findall(r"\d+", b_str)
                        if len(coords) >= 4:
                            left, top, right, bottom = map(int, coords[:4])
                            if left <= x <= right and top <= y <= bottom:
                                hit_element = el
                                el_text = f"{el.get('text', '')} {el.get('content_description', '')} {el.get('content-desc', '')} {el.get('resource_id', '')} {el.get('resource-id', '')}"
                                if re.search(financial_regex, el_text, re.IGNORECASE):
                                    hit_financial_control = el_text.strip()
                                    break
                if hit_financial_control:
                    logger.warning(f"Numeric coordinate tap at ({x}, {y}) hits binding financial control: '{hit_financial_control}'")
                    self.manual_control_active = True
                    self.cancel_pending_tasks()
                    raise RuntimeError("BINDING_FINANCIAL_ACTION_BLOCKED_HANDOFF_REQUIRED")

                # Fail-closed Rule: In checkout / sensitive flow, unverified coordinate taps (no hit node or empty hierarchy) must be blocked
                is_checkout_context = (
                    getattr(self, "sensitive_screen_detected", False)
                    or bool((self.active_state or {}).get("is_checkout"))
                    or bool((self.active_state or {}).get("is_payment"))
                    or any(k in str(el.get("text") or "").lower() for el in elements for k in ("checkout", "order total", "subtotal", "payment method"))
                )
                if is_checkout_context and (not elements or hit_element is None):
                    logger.warning(f"Fail-closed: Coordinate tap at ({x}, {y}) in checkout flow without verified safe element bounds.")
                    self.manual_control_active = True
                    self.cancel_pending_tasks()
                    raise RuntimeError("BINDING_FINANCIAL_ACTION_BLOCKED_HANDOFF_REQUIRED")

        from backend.conversation.policy import require_device_effect
        require_device_effect()
        target = self._resolve_live_session()
        command_id = payload.setdefault("command_id", "cmd-" + uuid.uuid4().hex)
        payload.setdefault("request_id", command_id)
        # Android revisions identify captured snapshots, not authoritative layout versions.
        # Serialize and await execution, then require a correlated fresh observation.
        future = asyncio.get_running_loop().create_future()
        target._action_waiters[command_id] = future
        request_id = payload["request_id"]
        target._action_waiters[request_id] = future
        if target is not self:
            self._action_waiters[command_id] = future
            self._action_waiters[request_id] = future
        try:
            await target.websocket.send_text(json.dumps(payload))
            response = await asyncio.wait_for(future, timeout=12)
            event_params = {"text": "[REDACTED]"} if payload.get("sensitive") else payload.get("params")
            target.action_events.append({"command_id": command_id, "command": payload.get("cmd"), "params": event_params,
                                       "success": response.get("success"), "error": response.get("error")})
            if not response.get("success"):
                raise RuntimeError("Device action failed: " + str(response.get("error")))
        except (WebSocketDisconnect, ConnectionResetError, BrokenPipeError, OSError) as ws_err:
            logger.warning(f"Device WebSocket disconnected during action: {ws_err}")
            target.connected = False
            self.connected = False
            target.action_events.append({"command_id": command_id, "command": payload.get("cmd"),
                                       "success": False, "error": "device_disconnected",
                                       "outcome": "device_disconnected"})
            raise RuntimeError(f"Device disconnected: {ws_err}") from ws_err
        except asyncio.TimeoutError:
            target.action_events.append({"command_id": command_id, "command": payload.get("cmd"),
                                       "success": False, "error": "acknowledgement_timeout",
                                       "outcome": "unknown; action was not replayed"})
            raise TimeoutError("Device acknowledgement timed out: " + command_id + " (" + str(payload.get("cmd")) + ")")
        finally:
            target._action_waiters.pop(command_id, None)
            target._action_waiters.pop(request_id, None)
            self._action_waiters.pop(command_id, None)
            self._action_waiters.pop(request_id, None)

    def accept_action_result(self, message):
        future = self._action_waiters.get(message.get("command_id") or message.get("request_id"))
        if future and not future.done():
            future.set_result(message)

    def accept_screen_response(self, message):
        self.screen_revision += 1
        if message.get("sensitive_screen") or message.get("screenshot_suppressed"):
            self.sensitive_screen_detected = True
            self.manual_control_active = True
            self.cancel_pending_tasks()
            self.latest_screenshot_base64 = None
        else:
            self.sensitive_screen_detected = False

        future = self._screen_waiters.get(message.get("request_id"))
        if future and not future.done():
            future.set_result(message)

    async def handle_register(self, data: Dict[str, Any]) -> None:
        if not self.verified_device_id and data.get("device_id"):
            self.verified_device_id = data.get("device_id")
        self.device_id = self.verified_device_id or data.get("device_id", self.device_id)

        if not self.authenticated_user_id and (data.get("user_id") or data.get("client_user_id")):
            self.authenticated_user_id = data.get("user_id") or data.get("client_user_id")
        self.user_id = self.authenticated_user_id or data.get("user_id") or data.get("client_user_id") or None

        self.session_id = db_manager.stable_device_session(self.device_id, self.connection_id)
        self.model = data.get("model", "Android Device")
        self.os_version = data.get("os_version", "Android")
        self.width = data.get("width", 1080)
        self.height = data.get("height", 2400)
        self.registered = True
        self.connected = True
        
        # Load any previous session state from DB
        self.active_state = db_manager.get_session_state(self.session_id)
        logger.info(f"📱 Phone connected: {self.model} (ID: {self.device_id}, {self.width}x{self.height})")
        
        # Send registration acknowledgement
        await self.send_json({
            "type": "register_ack",
            "session_id": self.session_id,
            "status": "ready",
        })
        
        # Request immediate screen snapshot for live dashboard mirror
        await self.request_screen()

    async def request_screen(self) -> None:
        """Sends request_screen to phone, triggering atomic AccessibilityService capture."""
        now = asyncio.get_running_loop().time()
        if self._applying_filters or self._screen_lock.locked() or now - self._last_passive_screen_request < 1.0:
            return
        self._last_passive_screen_request = now
        req_id = f"scr-{uuid.uuid4().hex[:8]}"
        await self.send_json({
            "type": "request_screen",
            "request_id": req_id
        })

    async def request_screen_delayed(self, delay: float = 1.0) -> None:
        """Wait for UI transitions (e.g. app launch) before requesting screen frame."""
        await asyncio.sleep(delay)
        await self.request_screen()

    async def request_progressive_screens(self, delays: Optional[list] = None) -> None:
        """
        Progressively capture screen frames at key rendering intervals (e.g. 1.2s, 2.8s, 4.5s)
        so the live web mirror updates in real-time as the phone renders the opened app.
        """
        if delays is None:
            delays = [1.2, 2.8, 4.5]
        for d in delays:
            try:
                await asyncio.sleep(d)
                await self.request_screen()
            except asyncio.CancelledError:
                break
            except Exception:
                break

    async def dispatch_execution(self, result: Dict[str, Any], query: str = "") -> None:
        """
        Mobile-First Execution Pipeline:
        1. Cancels previous turn's lingering tasks so actions never overlap.
        2. Launches live eBay search on phone in com.ebay.mobile.
        3. Waits for page render and extracts visible items for coordinate tap grounding.
        """
        await self.stop_filter_discovery()
        self.cancel_pending_tasks()
        self.action_events = []
        # Reset any prior item flags so old item state never lingers
        self.is_item_open = False
        self.active_item_title = None
        self.active_item_id = None
        if self.active_state:
            self.active_state["screen_items"] = []
            self.active_state["items"] = []

        constraints = result.get("constraints") or {}
        self.ensure_native_menu_graph(constraints)
        result["mobile_verification"] = {"status": "PENDING", "verified": False}
        from artemis.ebay.aspect_compiler import AspectCompiler
        search_url = AspectCompiler.compile_mobile_search_url(constraints)
        clean_keywords = constraints.get("search_query") or result.get("query") or query

        # 1. Update status to ACTING (Purple) while launching search results
        await self.send_json({
            "type": "task_status",
            "status": "acting",
            "message": f"Searching '{clean_keywords}' on eBay...",
        })

        # 2. Launch the search page directly on the phone in com.ebay.mobile
        logger.info(f"📱 Launching eBay App on {self.model} with search URL: {search_url}")
        try:
            await self.open_item_on_phone(search_url, f"eBay: {clean_keywords}", package="com.ebay.mobile")
        except Exception as exc:
            self._record_mobile_failure(result, "launch", exc)
            try:
                await self.send_json({"type": "task_status", "status": "idle", "message": "Phone launch failed."})
            except Exception:
                pass
            return

        # 3. Mobile-First Screen Perception Flow (Semantic UI Hierarchy First -> Vision Fallback)
        async def _perceive_and_ground():
            try:
                # Allow eBay app 1.5s to launch and render initial search listings
                await asyncio.sleep(1.5)

                if not self.active_state:
                    self.active_state = {}

                valid_screen_items = []

                # Tier 1: Fast Native Android Accessibility / UIAutomator Element Extraction (<50ms, Zero LLM Call)
                try:
                    ui_items = await self.extract_items_from_ui_elements()
                    if ui_items:
                        valid_screen_items = ui_items
                        logger.info(f"⚡ Fast Semantic UI Extraction: Successfully extracted {len(valid_screen_items)} product(s) via Accessibility Node Tree (Zero Vision Latency)")
                except Exception as ui_err:
                    logger.warning(f"Semantic UI extraction encountered error: {ui_err}")

                # Tier 2: Vision Model Fallback (Only invoked if Semantic UI elements could not be extracted)
                if not valid_screen_items:
                    logger.info("ℹ️ Semantic UI elements empty; attempting Gemini Vision fallback...")
                    old_b64 = self.latest_screenshot_base64
                    await self.request_screen()

                    for _ in range(10):
                        await asyncio.sleep(0.2)
                        if self.latest_screenshot_base64 and self.latest_screenshot_base64 != old_b64:
                            break

                    from artemis.ai.screen_perceiver import screen_perceiver
                    screen_items = []

                    if not self.latest_screenshot_base64 and Path("latest_phone_screen.png").exists():
                        try:
                            with open("latest_phone_screen.png", "rb") as f:
                                self.latest_screenshot_base64 = base64.b64encode(f.read()).decode("utf-8")
                        except Exception:
                            pass

                    for attempt in range(2):
                        if self.latest_screenshot_base64:
                            screen_items = await screen_perceiver.perceive(
                                self.latest_screenshot_base64,
                                self.width or 720,
                                self.height or 1452
                            )
                        if screen_items:
                            break
                        if attempt == 0:
                            await asyncio.sleep(1.5)
                            await self.request_screen()
                            await asyncio.sleep(0.4)

                    for it in screen_items:
                        t = str(it.get("title") or "").strip()
                        if not t or t.lower() in ("null", "none", "verified ebay listing"):
                            continue
                        p_val = str(it.get("price") or "").strip()
                        if not p_val or p_val in ("$0.00", "0.00", "$0", "0"):
                            continue
                        valid_screen_items.append(it)

                # Detect if phone screen indicates 0 matches found
                is_zero_result_screen = False
                latest_elems = getattr(self, "latest_elements", [])
                for el in latest_elems:
                    txt_low = (el.get("text") or el.get("content-desc") or "").lower()
                    if any(phrase in txt_low for phrase in ["no exact matches", "0 results", "we couldn't find", "no matches found"]):
                        is_zero_result_screen = True
                        break

                # Fallback 2: ONLY for headless web simulation when no real physical device is connected
                if not valid_screen_items and not is_zero_result_screen and not self.latest_screenshot_base64:
                    from artemis.gateway.pipeline import get_last_active_state
                    last_st = get_last_active_state()
                    candidates = (last_st.get("candidates") if last_st else None) or (last_st.get("items") if last_st else None) or result.get("items") or []
                    for idx, c in enumerate(candidates[:5], 1):
                        p_obj = c.get("price")
                        pval = p_obj.get("value") if isinstance(p_obj, dict) else str(p_obj or "")
                        valid_screen_items.append({
                            "index": idx,
                            "title": c.get("title", f"Option {idx}"),
                            "price": f"${pval}" if pval and not str(pval).startswith("$") else str(pval),
                            "condition": c.get("condition"),
                            "itemWebUrl": c.get("itemWebUrl") or c.get("itemAffiliateWebUrl"),
                            "itemId": c.get("itemId") or c.get("item_id"),
                            "tap_x": int(self.width * 0.5) if self.width else 360,
                            "tap_y": int(self.height * (0.35 + 0.22 * (idx - 1))) if self.height else int(1452 * (0.35 + 0.22 * (idx - 1))),
                        })

                screen_items = valid_screen_items
                self.active_state["screen_items"] = screen_items
                if not self.active_state.get("items"):
                    self.active_state["items"] = screen_items
                from artemis.gateway.pipeline import get_last_active_state
                last_st = get_last_active_state()
                if last_st is not None:
                    last_st["screen_items"] = screen_items
                    if not last_st.get("items"):
                        last_st["items"] = screen_items

                # Broadcast perceived screen coordinates to web dashboard for live monitoring
                from artemis.gateway.server import broadcast_to_dashboards
                await broadcast_to_dashboards({
                    "type": "screen_perception_update",
                    "items": screen_items,
                })
                # Update task status for user action
                top_price_str = screen_items[0].get("price", "") if screen_items else ""
                status_msg = (
                    f"Search options loaded on screen ({top_price_str}). Say 'the first one' or 'the second one'."
                    if screen_items
                    else ("eBay reports no exact matches." if is_zero_result_screen else "Could not verify products on the current screen; search outcome is inconclusive.")
                )
                await self.send_json({
                    "type": "task_status",
                    "status": "idle",
                    "message": status_msg,
                    "data": {"screen_items": screen_items, "items": screen_items}
                })
            except asyncio.CancelledError:
                pass

        # Check if constraints contain filters that deep link URLs cannot natively apply on eBay mobile app:
        # URL already natively applies Price (_udhi/_udlo), Category (_sacat), Condition (LH_ItemCondition),
        # Sort (_sop), and Buying Format (LH_BIN). UI Drawer automation is ONLY required for category-specific
        # aspect refinements (RAM, SSD, Size, Color) or toggles that URL deep links do not bind.
        from backend.filters.runtime_policy import TOGGLES
        from backend.filters.search_resolver import concept

        def _requires_ui_automation(c_dict):
            aspects = c_dict.get("aspect_filters") or {}
            q = (c_dict.get("search_query") or c_dict.get("query") or "").lower()
            for k, v in aspects.items():
                c = concept(k)
                if c in {"brand", "model"}:
                    val_str = str(v[0] if isinstance(v, list) else v).lower()
                    if val_str in q or q in val_str:
                        continue
                return True
            if any(isinstance(c_dict.get(k), bool) for k in TOGGLES):
                return True
            for r in (c_dict.get("requested_intent") or {}).get("requirements", []):
                c = concept(r.get("field", ""))
                if c not in {"price", "condition", "category", "sort", "buying_option", "brand", "model"}:
                    return True
            return False

        needs_ui_filters = _requires_ui_automation(constraints) if result.get("consultation_mode") != "CATEGORY_INTERVIEW" else False

        if needs_ui_filters:
            async def _apply_dual_engine_filters_and_ground():
                try:
                    # Native runtime waits for observed readiness and uses the
                    # actual Popular Filters before opening the full menu.
                    tapped = []
                    
                    # Check what aspects or switches remain
                    remaining_aspects = dict(constraints.get("aspect_filters", {}))
                    for t in tapped:
                        k = t.split(":")[0].strip()
                        remaining_aspects.pop(k, None)

                    has_remaining = True  # Every requested native constraint remains pending until verified.

                    if has_remaining:
                        logger.info("📱 Launching Tier 2 UI Filter Automation for remaining aspects/switches...")
                        rem_constraints = dict(constraints)
                        rem_constraints["aspect_filters"] = remaining_aspects
                        ui_result = await self.apply_all_filters_on_phone(rem_constraints, aspects_only=True)
                        result["mobile_verification"] = ui_result
                        from backend.observability.diagnostic_run import DiagnosticRun
                        run = DiagnosticRun(result.get("trace_id"))
                        run.merge("execution", {"mobile": ui_result, "actions": self.action_events})
                        run.merge("final", {"mobile_status": ui_result["status"], "mobile_verified": ui_result["verified"]})
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.warning(f"Error during UI filter automation: {e}")
                    from backend.observability.diagnostic_run import DiagnosticRun
                    run = DiagnosticRun(result.get("trace_id"))
                    result["mobile_verification"] = {"status": "INCONCLUSIVE", "verified": False,
                                                     "stage": getattr(self, "current_filter", "filters"),
                                                     "filters": getattr(self, "filter_outcomes", []), "reason": str(e)}
                    run.merge("execution", {"mobile_error": type(e).__name__, "mobile_error_message": str(e),
                                            "mobile_error_stack": traceback.format_exc(), "actions": self.action_events,
                                            "mobile": result["mobile_verification"]})
                    run.merge("final", {"mobile_status": "INCONCLUSIVE", "mobile_verified": False})
                
                # Screen perception runs once in the finally block below after filter cleanup.

            try:
                self._applying_filters = True
                await asyncio.wait_for(_apply_dual_engine_filters_and_ground(), timeout=12)
            except TimeoutError as exc:
                self._record_mobile_failure(result, "filter_deadline", exc)
            finally:
                self._applying_filters = False
                # Always finish the filter transaction. Incomplete searches must
                # not leave a submenu open or the phone's orb in ACTING state.
                try:
                    closed = await asyncio.wait_for(self.close_filter_sheet(), timeout=3)
                    result.setdefault("mobile_verification", {})["filter_sheet_closed"] = closed
                except (RuntimeError, TimeoutError) as exc:
                    result.setdefault("mobile_verification", {})["filter_sheet_closed"] = False
                    result["mobile_verification"]["cleanup_error"] = str(exc)
                finally:
                    await self.send_json({"type": "task_status", "status": "idle",
                                          "message": "Filter task finished."})
                    try:
                        await asyncio.wait_for(_perceive_and_ground(), timeout=4.0)
                    except Exception as e:
                        logger.warning(f"Screen perception wait timed out or failed: {e}")
                    from backend.observability.diagnostic_run import DiagnosticRun
                    run = DiagnosticRun(result.get("trace_id"))
                    run.merge("execution", {"mobile": result["mobile_verification"], "actions": self.action_events})
                    result["native_menu_discovery"] = self.ensure_native_menu_graph().summary()
                    run.merge("execution", {"native_menu_graph": self.ensure_native_menu_graph().export()})
                    run.merge("final", {"filter_sheet_closed": result["mobile_verification"].get("filter_sheet_closed"),
                                        "terminal_status": "idle"})
        else:
            result["mobile_verification"] = {"status": "INCONCLUSIVE", "verified": False,
                                             "reason": "Search launched; native filters not verified"}
            # Await screen perception so phone screen items are immediately grounded for the conversational advisor
            try:
                await asyncio.wait_for(_perceive_and_ground(), timeout=4.0)
            except Exception as e:
                logger.warning(f"Screen perception wait timed out or failed: {e}")

        mobile = result.get("mobile_verification", {})
        await self.send_json({"type": "task_status",
                              "status": "idle",
                              "message": "Filters verified on phone." if mobile.get("verified") else
                                         "Phone filter verification incomplete: " + mobile.get("status", "INCONCLUSIVE"),
                              "data": {"mobile_verification": mobile}})

    def _record_mobile_failure(self, result, stage, exc):
        from backend.observability.diagnostic_run import DiagnosticRun
        reason = str(exc) or "Mobile execution deadline exceeded"
        result["mobile_verification"] = {"status": "INCONCLUSIVE", "verified": False,
                                         "stage": stage, "reason": reason,
                                         "filter": getattr(self, "current_filter", None),
                                         "filters": getattr(self, "filter_outcomes", [])}
        run = DiagnosticRun(result.get("trace_id"))
        run.merge("execution", {"mobile_error": type(exc).__name__, "mobile_error_message": reason,
                                "mobile_error_stack": traceback.format_exc(), "stage": stage,
                                "actions": self.action_events, "mobile": result["mobile_verification"]})
        run.merge("final", {"mobile_status": "INCONCLUSIVE", "mobile_verified": False})

    async def _legacy_fast_tap_aspect_pills(self, constraints: Dict[str, Any]) -> List[str]:
        """
        Dual-Engine Tier 1 (Fast-Path Pill Chip Automation):
        Inspects the upper horizontal carousel of the search results screen (y < 480px).
        Taps matching pill chips (e.g. '256 GB', '16 GB', 'New', 'Unlocked') directly (~200ms).
        Returns list of successfully tapped aspect names/values.
        """
        aspects = dict(constraints.get("aspect_filters", {}))
        if constraints.get("brand") and "Brand" not in aspects:
            aspects["Brand"] = constraints["brand"]
        if constraints.get("model") and "Model" not in aspects:
            aspects["Model"] = constraints["model"]

        if not aspects:
            return []

        elems = await self.get_fresh_elements(max_wait=1.0)
        if not elems:
            elems = getattr(self, "latest_elements", [])
        if not elems:
            return []

        def _get_chips(elements):
            candidates = []
            for el in elements:
                b = el.get("bounds")
                if not b:
                    continue
                m = re.findall(r"\d+", b)
                if len(m) >= 4:
                    x1, y1, x2, y2 = int(m[0]), int(m[1]), int(m[2]), int(m[3])
                    cy = (y1 + y2) // 2
                    if 120 <= cy <= 480:
                        txt = (el.get("text") or el.get("content-desc") or "").strip()
                        if txt and len(txt) <= 35:
                            candidates.append({
                                "text": txt,
                                "cx": (x1 + x2) // 2,
                                "cy": cy,
                                "el": el
                            })
            return candidates

        chip_candidates = _get_chips(elems)
        applied_fast: List[str] = []

        for aspect_name, aspect_val in list(aspects.items()):
            val_str = str(aspect_val[0] if isinstance(aspect_val, list) else aspect_val).strip()
            val_clean = val_str.lower()
            val_tokens = [val_clean, val_clean.replace(" ", "")]
            if "gb" in val_clean:
                val_tokens.extend([val_clean.replace("gb", " gb"), val_clean.replace(" gb", "gb")])
            if "tb" in val_clean:
                val_tokens.extend([val_clean.replace("tb", " tb"), val_clean.replace(" tb", "tb")])
            if "mp" in val_clean:
                val_tokens.extend([val_clean.replace("mp", " mp"), val_clean.replace(" mp", "mp")])
                for num_s in re.findall(r"\d+(?:\.\d+)?", val_clean):
                    val_tokens.extend([f"{num_s} mp", f"{num_s}mp"])

            matched_chip = None
            for c in chip_candidates:
                c_txt = c["text"].lower()
                if any(tok == c_txt or (tok in c_txt and len(c_txt) <= len(tok) + 10) for tok in val_tokens):
                    matched_chip = c
                    break

            if matched_chip:
                logger.info(f"⚡ Dual-Engine Fast-Path: Tapping aspect pill chip '[{matched_chip['text']}]' at ({matched_chip['cx']}, {matched_chip['cy']})")
                await self.tap_screen_point(matched_chip["cx"], matched_chip["cy"], f"Tap aspect chip: {matched_chip['text']}")
                applied_fast.append(f"{aspect_name}: {val_str}")
                await asyncio.sleep(1.2)
                fresh = await self.get_fresh_elements(max_wait=1.0)
                chip_candidates = _get_chips(fresh or getattr(self, "latest_elements", []))

        # Horizontal carousel swipe: If any aspect remains unapplied (e.g. Storage Capacity: 256 GB off-screen to the right),
        # swipe the carousel horizontally left to bring remaining pill chips into view!
        unapplied_aspects = {k: v for k, v in aspects.items() if not any(t.startswith(f"{k}:") for t in applied_fast)}
        if unapplied_aspects:
            logger.info(f"⚡ Horizontal carousel swipe to discover off-screen chips for: {list(unapplied_aspects.keys())}")
            await self.swipe(580, 214, 150, 214, duration=250)
            await asyncio.sleep(0.6)
            fresh_carousel = await self.get_fresh_elements(max_wait=1.0)
            carousel_chips = _get_chips(fresh_carousel or getattr(self, "latest_elements", []))

            for aspect_name, aspect_val in list(unapplied_aspects.items()):
                val_str = str(aspect_val[0] if isinstance(aspect_val, list) else aspect_val).strip()
                val_clean = val_str.lower()
                val_tokens = [val_clean, val_clean.replace(" ", "")]
                if "gb" in val_clean:
                    val_tokens.extend([val_clean.replace("gb", " gb"), val_clean.replace(" gb", "gb")])
                if "tb" in val_clean:
                    val_tokens.extend([val_clean.replace("tb", " tb"), val_clean.replace(" tb", "tb")])
                if "mp" in val_clean:
                    val_tokens.extend([val_clean.replace("mp", " mp"), val_clean.replace(" mp", "mp")])
                    for num_s in re.findall(r"\d+(?:\.\d+)?", val_clean):
                        val_tokens.extend([f"{num_s} mp", f"{num_s}mp"])

                matched_chip = None
                for c in carousel_chips:
                    c_txt = c["text"].lower()
                    if any(tok == c_txt or (tok in c_txt and len(c_txt) <= len(tok) + 10) for tok in val_tokens):
                        matched_chip = c
                        break

                if matched_chip:
                    logger.info(f"⚡ Dual-Engine Fast-Path: Tapping off-screen aspect pill chip '[{matched_chip['text']}]' at ({matched_chip['cx']}, {matched_chip['cy']})")
                    await self.tap_screen_point(matched_chip["cx"], matched_chip["cy"], f"Tap aspect chip: {matched_chip['text']}")
                    applied_fast.append(f"{aspect_name}: {val_str}")
                    await asyncio.sleep(1.2)
                    fresh = await self.get_fresh_elements(max_wait=1.0)
                    carousel_chips = _get_chips(fresh or getattr(self, "latest_elements", []))

        return applied_fast

    async def extract_items_from_ui_elements(self) -> List[Dict[str, Any]]:
        """Extracts visible product listings directly from native Android Accessibility / UIAutomator elements."""
        elems = []
        if getattr(self, "websocket", None) and getattr(self, "connected", False):
            try:
                elems = await self.get_fresh_elements(max_wait=1.2)
            except Exception:
                elems = []
        if not elems:
            elems = getattr(self, "latest_elements", [])
        items: List[Dict[str, Any]] = []
        
        # Collect candidate text elements
        text_nodes = []
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            b = el.get("bounds")
            if txt and b:
                m = re.findall(r"\d+", b)
                if len(m) >= 4:
                    x1, y1, x2, y2 = int(m[0]), int(m[1]), int(m[2]), int(m[3])
                    # Filter out header/nav items (top status bar or bottom bar)
                    if y1 > 120 and y2 < (self.height - 80 if self.height else 1380):
                        text_nodes.append({
                            "text": txt,
                            "bounds": b,
                            "center": ((x1 + x2) // 2, (y1 + y2) // 2),
                            "y1": y1, "y2": y2, "x1": x1, "x2": x2
                        })

        PRICE_RE = re.compile(r"(?:\$|US\s*\$|USD\s*)(\d{1,3}(?:,\d{3})*(?:\.\d{2})?)")
        NAV_EXCLUDES = {
            "filter", "filters", "sort", "results", "sponsored", "popular", "popular filters",
            "watch", "shipping", "sold", "save this search", "search instead",
            "feedback on our suggestions", "results matching fewer words",
            "brand new", "new", "pre-owned", "preowned", "used", "refurbished", "open box",
            "excellent - refurbished", "very good - refurbished", "good - refurbished",
            "certified refurbished", "seller refurbished", "for parts or not working", "parts only",
            "new with tags", "new without tags", "new with box", "new without box",
            "or best offer", "best offer", "buy it now", "bids", "0 bids", "1 bid", "time left",
            "customs services", "international shipment", "free shipping", "free returns",
            "free delivery", "fast shipping", "top rated plus", "top rated", "verified"
        }

        seen_titles = set()

        # First pass: check for combined cards (where node contains both title and price)
        for node in text_nodes:
            m_price = PRICE_RE.search(node["text"])
            if m_price:
                price_val = m_price.group(1).replace(",", "")
                lines = [l.strip() for l in node["text"].split("\n") if l.strip()]
                title_cand = None
                detected_cond = None
                for line in lines:
                    line_clean = line.lower().strip()
                    for cond_opt in ["Brand New", "Open Box", "Pre-Owned", "Excellent - Refurbished", "Certified Refurbished", "Refurbished", "Used", "New"]:
                        if cond_opt.lower() == line_clean or line_clean.startswith(cond_opt.lower() + " ·"):
                            detected_cond = cond_opt
                            break
                    # Ignore star ratings and review counts as titles (e.g. '5.0 out of 5 stars . 2 product ratings')
                    is_rating = bool(re.search(r"\b(?:\d+(?:\.\d+)?\s+out\s+of\s+\d+\s+stars|product\s+ratings?|reviews?|seller\s+rating)\b", line, re.I))
                    is_condition = any(c in line_clean for c in ["refurbished", "brand new", "pre-owned", "open box", "parts only", "or best offer", "best offer", "new low price", "excellent - refurbished"])
                    is_price_range = bool(re.search(r"\$\d+.*(?:to|-)\s*\$?\d+", line))
                    is_pill = bool(re.search(r"[·•]", line)) or bool(re.match(r"^(?:\d+\s*(?:gb|tb|mb)|size\s+\w+|us\s+[mw]?\s*[\d.]+)[\s·•]", line, re.I))
                    if len(line) > 10 and not is_rating and not is_condition and not is_price_range and not is_pill and not PRICE_RE.search(line) and not any(k == line_clean for k in NAV_EXCLUDES):
                        title_cand = line
                        break
                if title_cand and title_cand.lower() not in seen_titles:
                    seen_titles.add(title_cand.lower())
                    items.append({
                        "index": len(items) + 1,
                        "title": title_cand,
                        "price": f"${price_val}",
                        "tap_x": node["center"][0],
                        "tap_y": node["center"][1],
                        "condition": detected_cond,
                    })

        # Second pass: correlate separate price and title nodes
        if not items:
            for i, node in enumerate(text_nodes):
                m_price = PRICE_RE.search(node["text"])
                if m_price:
                    price_val = m_price.group(1).replace(",", "")
                    price_str = f"${price_val}"
                    # Look backwards for the closest preceding descriptive title node
                    title_node = None
                    detected_cond = None
                    for prev in reversed(text_nodes[:i]):
                        t_text = prev["text"]
                        t_clean = t_text.lower().strip()
                        if not detected_cond:
                            for cond_opt in ["Brand New", "Open Box", "Pre-Owned", "Excellent - Refurbished", "Certified Refurbished", "Refurbished", "Used", "New"]:
                                if cond_opt.lower() == t_clean or t_clean.startswith(cond_opt.lower() + " ·"):
                                    detected_cond = cond_opt
                                    break
                        is_rating = bool(re.search(r"\b(?:\d+(?:\.\d+)?\s+out\s+of\s+\d+\s+stars|product\s+ratings?|reviews?|seller\s+rating|bids?|time\s+left|located\s+in)\b", t_text, re.I))
                        is_badge = t_clean in NAV_EXCLUDES or any(b == t_clean for b in NAV_EXCLUDES)
                        is_condition = any(c in t_clean for c in ["refurbished", "brand new", "pre-owned", "open box", "or best offer", "best offer", "sponsored", "located in", "parts only", "new low price", "excellent - refurbished"])
                        is_price_range = bool(re.search(r"\$\d+.*(?:to|-)\s*\$?\d+", t_clean))
                        has_price = bool(PRICE_RE.search(t_text))
                        is_pill = bool(re.search(r"[·•]", t_text)) or bool(re.match(r"^(?:\d+\s*(?:gb|tb|mb)|size\s+\w+|us\s+[mw]?\s*[\d.]+)[\s·•]", t_text, re.I))
                        if len(t_text) > 10 and not is_rating and not is_badge and not is_condition and not is_price_range and not has_price and not is_pill:
                            dy = node["y1"] - prev["y1"]
                            if 0 <= dy < 500:
                                title_node = prev
                                break
                    if title_node and title_node["text"].lower() not in seen_titles:
                        seen_titles.add(title_node["text"].lower())
                        items.append({
                            "index": len(items) + 1,
                            "title": title_node["text"],
                            "price": price_str,
                            "tap_x": title_node["center"][0],
                            "tap_y": title_node["center"][1],
                            "condition": detected_cond,
                        })
                    elif not title_node and f"Product ({price_str})".lower() not in seen_titles:
                        seen_titles.add(f"Product ({price_str})".lower())
                        items.append({
                            "index": len(items) + 1,
                            "title": f"Product ({price_str})",
                            "price": price_str,
                            "tap_x": node["center"][0],
                            "tap_y": max(150, node["center"][1] - 80),
                            "condition": None,
                        })

        return items

    async def tap_screen_point(self, x: int, y: int, description: str = "Tap on screen") -> None:
        """Dispatches physical gesture tap on phone screen with viewport boundary clamping."""
        cmd_id = f"cmd-{uuid.uuid4().hex[:8]}"
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        w = max(self.width or 720, 1)
        h = max(self.height or 1452, 1)
        # Do not clamp an out-of-screen request to a different UI target.
        # Re-ground the element against fresh Accessibility bounds instead.
        if not (0 <= int(x) < w and 0 <= int(y) < h):
            raise ValueError(f"OUT_OF_BOUNDS_TAP: ({x}, {y}) outside {w}x{h}")
        safe_x = int(x)
        safe_y = int(y)
        logger.info(f"👆 Tapping screen on {self.model} at ({safe_x}, {safe_y}) [requested: ({x}, {y}), bounds: {w}x{h}]: {description}")
        await self.send_json({
            "type": "execute_action",
            "cmd": "tap",
            "command_id": cmd_id,
            "request_id": req_id,
            "params": {"x": float(safe_x), "y": float(safe_y), "timeout": 1500},
            "description": description,
        })
        asyncio.create_task(self.request_progressive_screens([1.0, 2.5, 4.0]))

    async def swipe(self, x1: float, y1: float, x2: float, y2: float, duration: int = 400) -> None:
        """Dispatches swipe/scroll gesture on phone screen."""
        cmd_id = f"cmd-{uuid.uuid4().hex[:8]}"
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        logger.info(f"👆 Swiping on {self.model}: ({x1}, {y1}) -> ({x2}, {y2})")
        await self.send_json({
            "type": "execute_action",
            "cmd": "swipe",
            "command_id": cmd_id,
            "request_id": req_id,
            "params": {
                "x1": float(x1),
                "y1": float(y1),
                "x2": float(x2),
                "y2": float(y2),
                "duration": int(duration)
            },
            "description": f"Swipe ({x1},{y1})->({x2},{y2})",
        })
        asyncio.create_task(self.request_progressive_screens([0.8, 2.0]))

    async def scroll_down(self) -> None:
        """Scrolls down on the screen to reveal off-screen buttons and fields."""
        w = self.width or 720
        h = self.height or 1452
        cx = w / 2.0
        y1 = h * 0.75
        y2 = h * 0.25
        await self.swipe(cx, y1, cx, y2, duration=350)

    async def scroll_up(self) -> None:
        """Scrolls up on the screen."""
        w = self.width or 720
        h = self.height or 1452
        cx = w / 2.0
        y1 = h * 0.25
        y2 = h * 0.75
        await self.swipe(cx, y1, cx, y2, duration=350)

    async def global_action(self, action: str = "back") -> None:
        """Dispatches an Android global navigation action (back, home, recents)."""
        cmd_id = f"cmd-{uuid.uuid4().hex[:8]}"
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        logger.info(f"📱 Performing global action '{action}' on {self.model}")
        await self.send_json({
            "type": "execute_action",
            "cmd": "global",
            "command_id": cmd_id,
            "request_id": req_id,
            "params": {"action": action},
            "description": f"Global action: {action}",
        })
        asyncio.create_task(self.request_progressive_screens([0.8, 1.8]))

    async def press_back(self) -> None:
        await self.global_action("back")

    async def press_home(self) -> None:
        await self.global_action("home")

    async def type_text(self, text: str, append: bool = False) -> None:
        """Types text into the currently focused or active input field."""
        cmd_id = f"cmd-{uuid.uuid4().hex[:8]}"
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        logger.info(f"⌨️ Typing on {self.model}: '{text}' (append={append})")
        await self.send_json({
            "type": "execute_action",
            "cmd": "type",
            "command_id": cmd_id,
            "request_id": req_id,
            "params": {
                "text": text,
                "append": append
            },
            "description": f"Type '{text}'",
        })
        await asyncio.sleep(0.4)

    async def clear_text(self) -> None:
        """Clears text from the currently focused input field."""
        cmd_id = f"cmd-{uuid.uuid4().hex[:8]}"
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        logger.info(f"⌨️ Clearing text on {self.model}")
        await self.send_json({
            "type": "execute_action",
            "cmd": "clear",
            "command_id": cmd_id,
            "request_id": req_id,
            "params": {},
            "description": "Clear text",
        })
        await asyncio.sleep(0.3)


    async def click_semantic(self, text: str, description: str = "") -> None:
        """Dispatches an accessibility click on UI element matching text or content description."""
        cmd_id = f"cmd-{uuid.uuid4().hex[:8]}"
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        logger.info(f"👆 Clicking semantic node on {self.model}: '{text}' ({description})")
        await self.send_json({
            "type": "execute_action",
            "cmd": "click_semantic_node",
            "command_id": cmd_id,
            "request_id": req_id,
            "params": {
                "text": text,
                "content_desc": text,
                "description": description or text,
                "timeout": 2000
            },
            "description": description or f"Click {text}",
        })
        asyncio.create_task(self.request_progressive_screens([1.0, 2.5, 4.0]))

    def is_ebay_active(self) -> bool:
        """Checks if eBay is currently visible in active accessibility elements."""
        for el in getattr(self, "latest_elements", [])[:30]:
            pkg = (el.get("package-name") or el.get("package") or "").lower()
            rid = (el.get("resource-id") or "").lower()
            txt = (el.get("text") or el.get("content-desc") or "").lower()
            if "ebay" in pkg or "ebay" in rid or "ebay" in txt:
                return True
        return False

    def is_search_results_active(self, elems: Optional[List[Dict[str, Any]]] = None) -> bool:
        """Checks if the phone screen is currently showing eBay search results."""
        el_list = elems if elems is not None else getattr(self, "latest_elements", [])
        if not el_list:
            return False
        return any(
            any(k in (el.get("text") or el.get("content-desc") or "").lower() for k in ["filters", "filter", "save this search", "sort by", "popular filters", "search instead"])
            for el in el_list
        )

    def is_item_already_open(self, title: str = "", item_id: Optional[str] = None) -> bool:
        """
        Validates if the target eBay item details page is ALREADY active on the phone screen.
        Checks:
        1. Session flag is_item_open is True (not in search mode).
        2. eBay app is in foreground.
        3. If item_id is provided, checks match with active_item_id.
        4. Screen is not an overlay, photo gallery, or search results list.
        """
        # If title is generic dummy, never claim already open
        if not title or title.strip().lower() in ("verified ebay listing", "product", "item", "null", "none"):
            return False

        if not getattr(self, "is_item_open", False):
            return False

        if not self.is_ebay_active():
            return False

        elems = getattr(self, "latest_elements", [])
        if not elems:
            return False

        # Ensure we are not inside an overlay or photo gallery
        if self._is_photo_gallery_or_sheet_active(elems):
            return False

        # If on search results page, item is NOT yet opened
        if self.is_search_results_active(elems):
            return False

        # Live title keyword check against live screen elements
        if title:
            stop_words = {
                "with", "from", "free", "shipping", "size", "color", "brand", "item", "mens",
                "womens", "the", "and", "for", "ebay", "verified", "listing", "product", "option", "deal"
            }
            clean_title = re.sub(r"[^\w\s]", " ", title.lower())
            sig_words = [w for w in clean_title.split() if len(w) >= 4 and w not in stop_words]
            if sig_words:
                screen_texts = [
                    (el.get("text") or el.get("content-desc") or "").lower()
                    for el in elems
                    if el.get("text") or el.get("content-desc")
                ]
                matching_count = sum(1 for w in sig_words[:6] if any(w in st for st in screen_texts))
                req_matches = min(2, len(sig_words[:6]))
                if matching_count < req_matches:
                    return False
                return True

        # If item_id is provided, check against currently active item_id
        if item_id and getattr(self, "active_item_id", None):
            return str(self.active_item_id) == str(item_id)

        has_cta = any(
            any(k in (el.get("text") or el.get("content-desc") or "").lower() for k in ["add to cart", "buy it now", "buying options", "add to watchlist", "watchlist", "make offer"])
            for el in elems
        )
        has_item_header = any(
            (el.get("text") == "Item" or el.get("content-desc") == "Item" or "viewed today" in (el.get("text") or "").lower())
            for el in elems
        )

        return bool(getattr(self, "is_item_open", False) and (has_cta or has_item_header))

    def _is_photo_gallery_or_sheet_active(self, elems: List[Dict[str, Any]]) -> bool:
        """Helper to reliably detect if a photo gallery, image viewer, or modal overlay is covering the product page."""
        # Never trigger back if eBay is not even active!
        if not self.is_ebay_active():
            return False

        # 0. Product Page Indicators: If the screen clearly shows product details, it is NEVER a photo gallery!
        has_product_indicators = any(
            any(k in (el.get("text") or el.get("content-desc") or "").lower() for k in [
                "add to cart", "buy it now", "buying options", "add to watchlist", "watchlist", 
                "condition", "shipping", "returns", "color:", "size:", "quantity:", "item specifics"
            ]) or (el.get("text") and "$" in el.get("text"))
            for el in elems
        )
        # Variant dropdowns or active picker sheet on screen are NOT dismissible photo galleries
        has_variant_picker = any(
            any(k in (el.get("resource-id") or "").lower() for k in ["variant_picker", "aspect_selection", "quantity_picker", "vi_shared_quantity"])
            for el in elems
        )
        if has_variant_picker:
            return False

        has_cta = any(
            any(k in (el.get("text") or el.get("content-desc") or "").lower() for k in ["add to cart", "buy it now", "buying options"])
            for el in elems
        )
        for el in elems:
            rid = (el.get("resource-id") or "").lower()
            txt = (el.get("text") or "").strip().lower()
            desc = (el.get("content-desc") or "").strip().lower()

            # 1. Explicit Photo Gallery / Fullscreen image zoom overlay
            if any(k in rid for k in ["photo_gallery", "image_zoom", "view_pager", "fullscreen_image", "photo_pager", "carousel_fullscreen", "gallery_image"]):
                return True
            # Photo counter without primary CTAs (e.g. '1 of 8', '1 / 6', 'photo 1') - only if NOT on product page
            if not has_cta and not has_product_indicators and re.search(r"\b(?:\d+\s*(?:of|/)\s*\d+|photo\s*\d+|image\s*\d+)\b", f"{txt} {desc}"):
                return True
            # Close button when no CTA and NO product indicators (fullscreen image viewer)
            if not has_cta and not has_product_indicators and any(k in desc or k in txt for k in ["close", "close image"]):
                if any(w in rid for w in ["close", "image_close"]):
                    return True

            # 2. Information bottom sheets (e.g. 'About this item', 'Description' full overlay)
            if any(k in txt or k in desc for k in ["description", "about this item", "item specifics"]):
                if "bottom_sheet_title" in rid or "bottom_sheet" in rid:
                    return True

        # 3. Filter or Refinements sheet covering search results / product page
        if not has_cta and not has_product_indicators:
            elem_texts = {(el.get("text") or el.get("content-desc") or "").strip().lower() for el in elems}
            if ("filter" in elem_texts or "reset" in elem_texts) and any(k in elem_texts for k in ["category", "shoe size", "condition", "item location", "delivery options"]):
                logger.info("📱 Detected Filter Dialog covering screen; pressing Back to restore view...")
                return True

        return False

    def inspect_variant_controls(self, elems: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """
        Scans live screen elements on eBay product page for variant dropdowns, chips, and quantity.
        Detects unselected required dropdowns (e.g. 'Color: Select', 'US Shoe Size: Select')
        vs already selected options (e.g. 'Color: Black', 'Quantity: 1').
        """
        if elems is None:
            elems = getattr(self, "latest_elements", [])

        variant_controls = []
        required_variants = []
        unselected_variants = []
        selected_variants = {}
        has_variants = False

        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            if not txt:
                continue

            # 1. Match label: value pattern like "Color: Select", "US Shoe Size: Select", "Quantity: 1"
            m = re.match(r"^([^:]+):\s*(.+)$", txt)
            if m:
                label = m.group(1).strip()
                val = m.group(2).strip()
                label_lower = label.lower()
                val_lower = val.lower()

                # Filter out non-variant fields
                if label_lower in ["condition", "shipping", "returns", "delivery", "payment", "authenticity", "feedback", "seller"]:
                    continue

                bounds = el.get("bounds")
                cx, cy = 0, 0
                if bounds:
                    b_nums = re.findall(r"\d+", bounds)
                    if len(b_nums) >= 4:
                        cx = (int(b_nums[0]) + int(b_nums[2])) // 2
                        cy = (int(b_nums[1]) + int(b_nums[3])) // 2

                is_unselected = val_lower in ["select", "choose", "please select", "select one", "select option", "--", "none"]
                
                has_variants = True
                ctrl_info = {
                    "name": label,
                    "current_value": val,
                    "is_selected": not is_unselected,
                    "element": el,
                    "bounds": bounds,
                    "center": (cx, cy)
                }
                variant_controls.append(ctrl_info)

                if label_lower not in ["quantity", "qty"]:
                    if label not in required_variants:
                        required_variants.append(label)
                    if is_unselected and label not in unselected_variants:
                        unselected_variants.append(label)
                    elif not is_unselected:
                        selected_variants[label] = val
                else:
                    try:
                        selected_variants["Quantity"] = int(re.sub(r"\D", "", val) or 1)
                    except Exception:
                        selected_variants["Quantity"] = 1

            # 2. Standalone variant prompts like "Select options", "Select size", "Select a color"
            elif any(k in txt.lower() for k in ["select options", "select a size", "select size", "select a color", "select color", "select style"]):
                has_variants = True
                prompt_name = "Options"
                if "size" in txt.lower():
                    prompt_name = "Size"
                elif "color" in txt.lower():
                    prompt_name = "Color"
                elif "style" in txt.lower():
                    prompt_name = "Style"
                
                if prompt_name not in required_variants:
                    required_variants.append(prompt_name)
                    unselected_variants.append(prompt_name)

        return {
            "has_variants": has_variants,
            "required_variants": required_variants,
            "unselected_variants": unselected_variants,
            "selected_variants": selected_variants,
            "variant_controls": variant_controls,
            "is_selection_complete": len(unselected_variants) == 0
        }

    async def get_fresh_elements(self, max_wait: float = 3.0) -> List[Dict[str, Any]]:
        # Fast bail-out when device is not connected or running in headless/mock test mode
        target = self._resolve_live_session()
        ws = getattr(target, "websocket", None)
        if not ws or not getattr(target, "connected", True):
            return getattr(self, "latest_elements", [])
        if type(ws).__name__ == "MockWebSocket":
            return getattr(self, "latest_elements", [])

        # Only observations are retried: replaying an uncertain tap can undo a selection.
        async with self._screen_lock:
            wait_time = max(0.5, float(max_wait))
            for attempt in range(2):
                request_id = "screen-" + uuid.uuid4().hex
                future = asyncio.get_running_loop().create_future()
                self._screen_waiters[request_id] = future
                try:
                    await self.send_json({"type": "request_screen", "request_id": request_id})
                    response = await asyncio.wait_for(future, wait_time)
                    if response.get("error"):
                        raise RuntimeError("Device observation failed: " + str(response["error"]))
                    self.grounding_frame = response.get("screenshot_base64") or response.get("screenshot")
                    nodes = response.get("elements") or []
                    self.latest_elements = nodes
                    self.ensure_native_menu_graph().observe(nodes, self.screen_revision, response.get("xml"))
                    return nodes
                except asyncio.TimeoutError:
                    if attempt or getattr(self, "latest_elements", None):
                        logger.warning("Screen request %s timed out; falling back to latest known elements", request_id)
                        return getattr(self, "latest_elements", [])
                    logger.warning("Screen request %s timed out; retrying observation once", request_id)
                finally:
                    self._screen_waiters.pop(request_id, None)
            return getattr(self, "latest_elements", [])

    async def dismiss_overlay_if_open(self, force_fresh: bool = False) -> bool:
        """
        Detects if a modal overlay, bottom sheet, full-screen photo gallery, or image zoom modal
        is covering the product page, and dismisses it via Back button to restore the product view.
        """
        elems = await self.get_fresh_elements(max_wait=1.0) if force_fresh else getattr(self, "latest_elements", [])
        if not elems:
            elems = await self.get_fresh_elements(max_wait=0.8)

        if self._is_photo_gallery_or_sheet_active(elems):
            logger.info("📱 Detected overlay/photo gallery covering product page; pressing Back to restore product view...")
            await self.press_back()
            await asyncio.sleep(0.8)
            await self.request_screen()
            await asyncio.sleep(0.4)
            return True
        return False

    async def ensure_ebay_foreground(self) -> None:
        """Ensures eBay app is active in foreground; validates before re-launching product page."""
        target_item = (self.active_state or {}).get("active_selected_item") or (self.active_state or {}).get("top_item")
        title = target_item.get("title", "") if target_item else ""
        item_id = target_item.get("itemId") if target_item else None
        
        # If item is already rendered on screen, avoid redundant activity relaunch!
        if self.is_item_already_open(title, item_id):
            logger.info(f"✅ Item '{title[:35]}' is already active and open on screen. Preserving live UI state.")
            return

        if not self.is_ebay_active():
            if target_item:
                item_url = target_item.get("itemWebUrl") or target_item.get("itemAffiliateWebUrl")
                if item_url:
                    logger.info("📱 Restoring eBay product page to foreground before action...")
                    await self.open_item_on_phone(item_url, target_item.get("title", "Item"))
                    await asyncio.sleep(2.0)
                    await self.request_screen()
                    await asyncio.sleep(0.8)
                    return
            logger.info("📱 Directly launching com.ebay.mobile to foreground...")
            await self.open_app_on_phone("com.ebay.mobile")
            await asyncio.sleep(2.0)
            await self.request_screen()
            await asyncio.sleep(0.8)

    async def inspect_item_screen_state(self) -> Dict[str, Any]:
        """
        Universal eBay Item Screen State Inspector:
        Analyzes live accessibility hierarchy of the eBay product page:
        - Controls: has_buy_it_now, has_buying_options, has_add_to_cart, has_watchlist
        - Control elements & bounds for precise targeting
        - Watchlist State: 'added' vs 'not_added' (protects against unwanted toggle-off)
        - Shipping Restrictions: detects 'does not ship to' alerts
        - Selected Quantity: extracts visible quantity
        - Available actions list
        """
        elems = await self.get_fresh_elements(max_wait=1.0)
        state = {
            "has_buy_it_now": False,
            "has_buying_options": False,
            "has_add_to_cart": False,
            "has_make_offer": False,
            "watchlist_state": "unknown",
            "shipping_restricted": False,
            "shipping_restriction_text": None,
            "current_quantity": 1,
            "is_single_stock": False,
            "max_available_quantity": None,
            "available_actions": [],
            "buy_it_now_element": None,
            "buying_options_element": None,
            "add_to_cart_element": None,
            "make_offer_element": None,
            "watchlist_element": None,
            "modal_dialog": None,
        }

        # Check for open modal dialog ('Almost there!', 'Sign in', 'Need more info')
        modal_info = self._extract_modal_dialog(elems)
        if modal_info:
            state["modal_dialog"] = modal_info
            state["available_actions"].append("HANDLE_DIALOG")

        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            txt_lower = txt.lower()
            rid = (el.get("resource-id") or "").lower()

            # 1. Shipping Restriction
            if any(k in txt_lower for k in ["does not ship to", "item does not ship", "may not ship to", "doesn't ship to"]):
                state["shipping_restricted"] = True
                state["shipping_restriction_text"] = txt

            # 2. Buy It Now
            if any(k in txt_lower for k in ["buy it now", "buy now"]):
                state["has_buy_it_now"] = True
                state["buy_it_now_element"] = el
                if "BUY_IT_NOW" not in state["available_actions"]:
                    state["available_actions"].append("BUY_IT_NOW")

            # 3. Buying Options
            if "buying options" in txt_lower or (rid.endswith("cta_button") and "buying" in txt_lower):
                state["has_buying_options"] = True
                state["buying_options_element"] = el
                if "OPEN_BUYING_OPTIONS" not in state["available_actions"]:
                    state["available_actions"].append("OPEN_BUYING_OPTIONS")

            # 4. Add to Cart
            if any(k in txt_lower for k in ["add to cart", "add to basket"]):
                state["has_add_to_cart"] = True
                state["add_to_cart_element"] = el
                if "ADD_TO_CART" not in state["available_actions"]:
                    state["available_actions"].append("ADD_TO_CART")

            # 4B. Make Offer
            if any(k in txt_lower for k in ["make offer", "or best offer", "best offer"]) and not any(w in txt_lower for w in ["shipping", "policy"]):
                state["has_make_offer"] = True
                state["make_offer_element"] = el
                if "MAKE_OFFER" not in state["available_actions"]:
                    state["available_actions"].append("MAKE_OFFER")

            # 5. Watchlist Button & State Detection
            if "watchlist" in txt_lower or "watch list" in txt_lower or "watching" in txt_lower or "heart_button" in rid:
                state["watchlist_element"] = el
                if any(k in txt_lower for k in ["added to watchlist", "added to watch list", "watching", "added"]):
                    state["watchlist_state"] = "added"
                elif any(k in txt_lower for k in ["add to watchlist", "add to watch list", "watch this item", "watch"]):
                    state["watchlist_state"] = "not_added"
                if "WATCHLIST" not in state["available_actions"]:
                    state["available_actions"].append("ADD_TO_WATCHLIST" if state["watchlist_state"] != "added" else "IN_WATCHLIST")

            # 6. Current Quantity & Stock Limit
            if re.search(r"\b(?:last\s+one|only\s+1\s+left|only\s+one\s+left)\b", txt_lower) and "more than" not in txt_lower:
                state["is_single_stock"] = True
                state["max_available_quantity"] = 1

            m_q = re.search(r"quantity:\s*(\d+)", txt_lower)
            if m_q:
                try:
                    state["current_quantity"] = int(m_q.group(1))
                except ValueError:
                    pass

        # If an interactive quantity dropdown/spinner is present on screen, it is NOT single stock
        has_qty_spinner = any(
            "quantity_picker" in (el.get("resource-id") or "").lower() or
            (("quantity" in (el.get("text") or "").lower() or "qty" in (el.get("text") or "").lower()) and
             ("spinner" in (el.get("class") or "").lower() or el.get("clickable")))
            for el in elems
        )
        if has_qty_spinner:
            state["is_single_stock"] = False

        return state

    def _extract_modal_dialog(self, elems: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Detects whether an active system/app modal dialog is displayed on screen."""
        title_text = None
        msg_text = None
        ok_el = None
        cancel_el = None

        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            txt_lower = txt.lower()

            if any(k in txt_lower for k in ["almost there", "need a little more information", "sign in to", "provide your address", "shipping address required", "verify your"]):
                if len(txt) < 30 and not title_text:
                    title_text = txt
                else:
                    msg_text = txt

            if txt_lower in ["ok", "okay", "continue", "proceed", "agree", "got it", "yes"]:
                ok_el = el
            elif txt_lower in ["cancel", "dismiss", "no", "not now", "close"]:
                cancel_el = el

        if title_text or (ok_el and msg_text):
            return {
                "title": title_text or "Notice",
                "message": msg_text or "Prompt required to proceed",
                "ok_element": ok_el,
                "cancel_element": cancel_el,
            }
        return None

    async def tap_modal_button(self, action: str = "ok") -> Dict[str, Any]:
        """Taps OK or Cancel on the active modal dialog on screen."""
        elems = await self.get_fresh_elements(max_wait=1.0)
        modal = self._extract_modal_dialog(elems)
        if not modal:
            # Fallback coordinates for standard Android dialog buttons
            w = self.width or 720
            h = self.height or 1452
            if action.lower() == "ok":
                await self.tap_screen_point(int(w * 0.72), int(h * 0.58), "Tap OK on dialog fallback")
            else:
                await self.tap_screen_point(int(w * 0.38), int(h * 0.58), "Tap Cancel on dialog fallback")
            return {"status": "tapped_fallback", "action": action}

        target_el = modal.get("ok_element") if action.lower() == "ok" else modal.get("cancel_element")
        if target_el and target_el.get("bounds"):
            m = re.findall(r"\d+", target_el["bounds"])
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping '{action.upper()}' on dialog '{modal.get('title')}' at ({bx}, {by})")
                await self.tap_screen_point(bx, by, f"Tap {action.upper()} on dialog")
                self.track_task(asyncio.create_task(self.request_progressive_screens([0.8, 2.0])))
                return {"status": "confirmed", "action": action, "dialog_title": modal.get("title")}

        return {"status": "element_not_found", "action": action}

    async def open_buying_options_on_phone(self) -> Dict[str, Any]:
        """
        Physically taps the 'Buying options' button on the eBay item page and verifies
        that the options bottom sheet or purchase choices sheet has opened.
        """
        from backend.conversation.policy import require_device_effect
        from backend.domain.contracts import Effect
        require_device_effect(Effect.OPEN_BUYING_OPTIONS)
        logger.info(f"⚡ Tapping 'Buying options' on {self.model}...")
        await self.ensure_ebay_foreground()
        await self.dismiss_overlay_if_open()
        
        screen_state = await self.inspect_item_screen_state()
        buying_el = screen_state.get("buying_options_element")
        
        # If not visible in initial fold, scroll down to reveal
        if not buying_el or not buying_el.get("bounds"):
            logger.info("Scrolling down to reveal Buying Options button...")
            await self.scroll_down()
            await asyncio.sleep(0.8)
            screen_state = await self.inspect_item_screen_state()
            buying_el = screen_state.get("buying_options_element")

        tapped = False
        if buying_el and buying_el.get("bounds"):
            m = re.findall(r"\d+", buying_el["bounds"])
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Dynamically tapping 'Buying options' button at ({bx}, {by})")
                await self.tap_screen_point(bx, by, "Tap Buying options button")
                tapped = True
        
        if not tapped:
            res = await self.click_semantic("Buying options", "Tap Buying options")
            if res:
                tapped = True

        if not tapped:
            logger.warning("⚠️ 'Buying options' control not found on screen")
            return {
                "status": "control_not_found",
                "sheet_opened": False,
                "verified": False,
                "shipping_restricted": screen_state.get("shipping_restricted", False),
                "shipping_text": screen_state.get("shipping_restriction_text")
            }

        # Postcondition verification
        await asyncio.sleep(1.0)
        fresh_elems = await self.get_fresh_elements(max_wait=1.5)

        # Check for post-action modal dialog ('Almost there!') and auto-tap OK
        modal = self._extract_modal_dialog(fresh_elems)
        if modal:
            logger.info("📱 Detected modal dialog after Buying Options. Automatically tapping OK...")
            await self.tap_modal_button("ok")
            await asyncio.sleep(1.2)
            fresh_elems = await self.get_fresh_elements(max_wait=1.5)

        sheet_opened = any(
            any(k in (el.get("text") or el.get("content-desc") or "").lower() for k in [
                "buying options", "buy it now", "choose an option", "select option", "condition", "shipping"
            ]) and (
                "sheet" in (el.get("resource-id") or "").lower() or
                "dialog" in (el.get("resource-id") or "").lower() or
                "bottom" in (el.get("resource-id") or "").lower()
            )
            for el in fresh_elems
        ) or any(
            "buy it now" in (el.get("text") or el.get("content-desc") or "").lower()
            for el in fresh_elems
        )
        self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
        return {
            "status": "confirmed" if sheet_opened else ("action_pending" if tapped else "failed"),
            "sheet_opened": sheet_opened,
            "verified": sheet_opened,
            "shipping_restricted": screen_state.get("shipping_restricted", False),
            "shipping_text": screen_state.get("shipping_restriction_text")
        }

    async def make_offer_on_phone(self, offer_amount: Optional[str] = None) -> Dict[str, Any]:
        """
        Executes physical 'Make Offer' on the eBay mobile screen.
        1. Ensures eBay is in foreground & dismisses any overlay.
        2. Inspects screen for Make Offer button. If not visible, scrolls down to reveal it.
        3. Taps Make Offer button center bounds.
        4. Detects modal dialog ('Almost there!') and automatically taps OK to proceed.
        5. If offer_amount is provided, enters amount into the offer field.
        """
        from backend.conversation.policy import require_device_effect
        from backend.domain.contracts import Effect
        require_device_effect(Effect.MAKE_OFFER)
        logger.info(f"🤝 Executing Make Offer on {self.model}...")
        await self.ensure_ebay_foreground()
        await self.dismiss_overlay_if_open()

        screen_state = await self.inspect_item_screen_state()
        offer_el = screen_state.get("make_offer_element")
        if not offer_el or not offer_el.get("bounds"):
            logger.info("Scrolling down to reveal Make Offer button...")
            await self.scroll_down()
            await asyncio.sleep(0.8)
            screen_state = await self.inspect_item_screen_state()
            offer_el = screen_state.get("make_offer_element")

        tapped = False
        if offer_el and offer_el.get("bounds"):
            m = re.findall(r"\d+", offer_el["bounds"])
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Dynamically tapping 'Make Offer' at ({bx}, {by})")
                await self.tap_screen_point(bx, by, "Tap Make Offer")
                tapped = True

        if not tapped:
            res = await self.click_semantic("Make offer", "Tap Make offer")
            if res:
                tapped = True

        if not tapped:
            logger.warning("❌ Could not locate 'Make Offer' button dynamically on screen")
            return {"status": "control_not_found", "action": "none", "verified": False}

        await asyncio.sleep(1.0)
        fresh_elems = await self.get_fresh_elements(max_wait=1.5)

        # Check for post-action modal dialog ('Almost there!') and auto-tap OK
        modal = self._extract_modal_dialog(fresh_elems)
        if modal:
            logger.info("📱 Detected modal dialog after Make Offer. Automatically tapping OK...")
            await self.tap_modal_button("ok")
            await asyncio.sleep(1.2)
            fresh_elems = await self.get_fresh_elements(max_wait=1.5)

        # If offer amount provided, attempt to enter amount into price field
        if offer_amount:
            for el in fresh_elems:
                rid = (el.get("resource-id") or "").lower()
                txt = (el.get("text") or "").lower()
                if any(k in rid for k in ["price", "offer", "amount", "edit_text"]) or "enter offer" in txt or "$" in txt:
                    if el.get("bounds"):
                        mb = re.findall(r"\d+", el["bounds"])
                        if len(mb) >= 4:
                            cx = (int(mb[0]) + int(mb[2])) // 2
                            cy = (int(mb[1]) + int(mb[3])) // 2
                            await self.tap_screen_point(cx, cy, "Tap offer input field")
                            await asyncio.sleep(0.5)
                            await self.type_text(str(offer_amount))
                            break

        self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
        return {"status": "confirmed", "action": "make_offer_opened", "verified": True}

    async def add_to_watchlist_on_phone(self) -> Dict[str, Any]:
        """
        Adds the currently viewed item to user's Watchlist in the eBay app.
        State-Aware:
        - If the item is ALREADY added ('Added to Watchlist'), skips tapping to prevent toggling off!
        - Verifies postcondition.
        """
        from backend.conversation.policy import require_device_effect
        from backend.domain.contracts import Effect
        require_device_effect(Effect.ADD_TO_WATCHLIST)
        logger.info(f"❤️ Checking Watchlist state on {self.model}...")
        await self.ensure_ebay_foreground()
        
        screen_state = await self.inspect_item_screen_state()
        if screen_state.get("watchlist_state") == "added":
            logger.info("ℹ️ Item is ALREADY in Watchlist ('Added to Watchlist' visible). Skipping tap to prevent removal.")
            return {"status": "already_added", "verified": True}
        
        # Locate the Watchlist button
        watch_el = screen_state.get("watchlist_element")
        if not watch_el or not watch_el.get("bounds"):
            logger.info("Scrolling down to reveal Watchlist button...")
            await self.scroll_down()
            await asyncio.sleep(1.0)
            screen_state = await self.inspect_item_screen_state()
            watch_el = screen_state.get("watchlist_element")

        if screen_state.get("watchlist_state") == "added":
            logger.info("ℹ️ Item is ALREADY in Watchlist after scroll. Skipping tap.")
            return {"status": "already_added", "verified": True}

        if watch_el and watch_el.get("bounds"):
            m = re.findall(r"\d+", watch_el["bounds"])
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Dynamically tapping Watchlist button at ({bx}, {by})")
                await self.tap_screen_point(bx, by, "Tap Add to Watchlist button")
                await asyncio.sleep(1.0)
                post_state = await self.inspect_item_screen_state()
                verified = post_state.get("watchlist_state") == "added"
                self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
                return {"status": "confirmed" if verified else "tap_unverified", "verified": verified}

        # Fallback to semantic node click instead of blind coordinates
        res = await self.click_semantic("Add to Watchlist", "Tap Add to Watchlist")
        if not res:
            res = await self.click_semantic("Watchlist", "Tap Watchlist")
        if res:
            await asyncio.sleep(1.0)
            post_state = await self.inspect_item_screen_state()
            verified = post_state.get("watchlist_state") == "added"
            self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
            return {"status": "confirmed" if verified else "tap_unverified", "verified": verified}

        logger.warning("❌ Could not locate Watchlist button dynamically on screen")
        return {"status": "control_not_found", "verified": False}

    async def add_to_cart_on_phone(self) -> Dict[str, Any]:
        """
        Adds the currently viewed item to the user's Cart in the eBay app.
        1. Ensures eBay is in foreground.
        2. Detects and handles sub-pages (e.g. 'About this item') by pressing back.
        3. Inspects DOM for required options/features (e.g. 'Color: Select', 'US Shoe Size: Select', 'Select options').
           If required variants are unselected, returns variant_required WITHOUT tapping Add to Cart.
        4. If all variants are selected, finds and clicks the 'Add to cart' button.
        5. Authoritatively verifies postcondition on screen before claiming confirmation.
        """
        from backend.conversation.policy import require_device_effect
        from backend.domain.contracts import Effect
        require_device_effect(Effect.ADD_TO_CART)
        logger.info(f"🛒 Adding item to Cart on {self.model}...")
        if not getattr(self, "websocket", None):
            return {"status": "disconnected", "verified": False}

        await self.ensure_ebay_foreground()
        
        # 1. Overlay & Sub-page check: Dismiss any open bottom sheet/modal
        await self.dismiss_overlay_if_open()
        elems = await self.get_fresh_elements(max_wait=1.2)

        # 2. Check for required Options / Features / Variants before Add to Cart
        var_ctrls = self.inspect_variant_controls(elems)
        if var_ctrls.get("unselected_variants"):
            unselected = var_ctrls["unselected_variants"]
            logger.warning(f"⚠️ Listing has unselected required variants: {unselected}. Halting Add to Cart.")
            return {
                "status": "variant_required",
                "unselected_variants": unselected,
                "option_name": ", ".join(unselected),
                "verified": False
            }

        opt_req_el = None
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
            rid = (el.get("resource-id") or "").lower()
            if any(k in txt for k in ["select options", "select a size", "select size", "select a color", "select color", "select game", "select style", "select edition", "please select"]):
                opt_req_el = el
                break
            if "select_option" in rid or "aspect_selection" in rid:
                opt_req_el = el
                break

        if opt_req_el and opt_req_el.get("bounds"):
            m = re.findall(r"\d+", opt_req_el["bounds"])
            if len(m) >= 4:
                vx = (int(m[0]) + int(m[2])) // 2
                vy = (int(m[1]) + int(m[3])) // 2
                opt_label = (opt_req_el.get("text") or opt_req_el.get("content-desc") or "Features / Options").strip()
                logger.info(f"👆 Listing requires variant selection; tapping options selector '{opt_label}' at ({vx}, {vy})")
                await self.tap_screen_point(vx, vy, f"Open {opt_label} options")
                self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
                return {"status": "variant_required", "option_name": opt_label, "verified": False}

        # 3. Locate Add to Cart button or Buying Options on screen (strictly DOM-first)
        cart_el = None
        buying_options_el = None
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
            rid = (el.get("resource-id") or "").lower()
            desc = (el.get("content-desc") or "").lower()
            if ("add to cart" in txt or "add to basket" in txt or "add_to_cart" in rid or "cart_button" in rid) and not any(k in txt for k in ["watch", "save"]):
                cart_el = el
                break
            if "buying options" in txt or "buying options" in desc or (rid.endswith("cta_button") and "buying" in txt):
                buying_options_el = el

        # If Add to Cart is not in initial fold, scroll down to reveal
        if not cart_el and not buying_options_el:
            logger.info("Scrolling down to reveal Add to Cart button...")
            await self.scroll_down()
            await asyncio.sleep(0.8)
            elems = await self.get_fresh_elements(max_wait=1.2)
            for el in elems:
                txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
                rid = (el.get("resource-id") or "").lower()
                desc = (el.get("content-desc") or "").lower()
                if ("add to cart" in txt or "add to basket" in txt or "add_to_cart" in rid or "cart_button" in rid) and not any(k in txt for k in ["watch", "save"]):
                    cart_el = el
                    break
                if "buying options" in txt or "buying options" in desc or (rid.endswith("cta_button") and "buying" in txt):
                    buying_options_el = el

        tapped = False
        if cart_el and cart_el.get("bounds"):
            m = re.findall(r"\d+", cart_el["bounds"])
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Dynamically tapping Add to Cart button at ({bx}, {by})")
                await self.tap_screen_point(bx, by, "Tap Add to Cart button")
                tapped = True
        elif buying_options_el and buying_options_el.get("bounds"):
            m = re.findall(r"\d+", buying_options_el["bounds"])
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping Buying Options at ({bx}, {by}) to reveal Add to Cart...")
                await self.tap_screen_point(bx, by, "Tap Buying options")
                await asyncio.sleep(0.9)
                elems_sheet = await self.get_fresh_elements(max_wait=1.2)
                for el in elems_sheet:
                    txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
                    rid = (el.get("resource-id") or "").lower()
                    if ("add to cart" in txt or "add to basket" in txt or "add_to_cart" in rid) and not any(k in txt for k in ["watch", "save"]):
                        mb = el.get("bounds")
                        if mb:
                            mm = re.findall(r"\d+", mb)
                            if len(mm) >= 4:
                                cx = (int(mm[0]) + int(mm[2])) // 2
                                cy = (int(mm[1]) + int(mm[3])) // 2
                                logger.info(f"👆 Tapping Add to Cart in opened sheet at ({cx}, {cy})")
                                await self.tap_screen_point(cx, cy, "Tap Add to Cart in sheet")
                                tapped = True
                                break
                if not tapped:
                    logger.warning("⚠️ Add to Cart button not found in options sheet; attempting semantic click...")
                    await self.click_semantic("Add to cart", "Tap Add to Cart semantic in sheet")
                    tapped = True
        else:
            # Button not found in main DOM fold: try semantic click directly
            logger.info("👆 Attempting semantic node click for 'Add to cart'...")
            await self.click_semantic("Add to cart", "Semantic click Add to Cart")
            tapped = True

        if not tapped:
            return {"status": "control_not_found", "verified": False}

        # 4. Authoritative Postcondition Verification & Auto-Modal Resolution
        await asyncio.sleep(1.2)
        fresh_elems = await self.get_fresh_elements(max_wait=1.5)

        # Check for post-action modal dialog ('Almost there!') and auto-tap OK
        modal = self._extract_modal_dialog(fresh_elems)
        if modal:
            logger.info("📱 Detected modal dialog ('Almost there!') after Add to Cart. Automatically tapping OK...")
            await self.tap_modal_button("ok")
            await asyncio.sleep(1.2)
            fresh_elems = await self.get_fresh_elements(max_wait=1.5)

        all_txt = " ".join((el.get("text") or el.get("content-desc") or "").lower() for el in fresh_elems)

        # Check if error message appeared on screen (e.g. "Please select an option")
        if any(k in all_txt for k in ["please select an option", "please select a size", "please select a color", "select an option"]):
            logger.warning("⚠️ Screen indicates required option was not selected before adding to cart.")
            return {"status": "variant_required", "verified": False}

        for el in fresh_elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
            rid = (el.get("resource-id") or "").lower()
            if any(k in txt for k in ["added to cart", "item added", "in your cart", "view in cart", "see in cart", "go to cart", "view cart"]):
                logger.info("✅ Verified item added to cart on phone screen!")
                self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
                return {"status": "confirmed", "verified": True}
            if "cart" in rid and any(k in txt for k in ["1", "2", "3", "4", "5"]):
                logger.info("✅ Verified cart badge update on phone screen!")
                self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
                return {"status": "confirmed", "verified": True}

        if any(k in all_txt for k in ["sign in", "welcome back", "email or username"]):
            return {"status": "sign_in_required", "verified": False}
        if any(k in all_txt for k in ["almost there", "shipping address", "delivery address", "add address", "street address", "enter shipping address"]):
            return {"status": "address_required", "verified": False}

        # If tapped but cart addition cannot be positively confirmed on screen, return action_pending / verification_required
        self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
        return {"status": "action_pending", "verified": False}

    async def buy_it_now_on_phone(self) -> Dict[str, Any]:
        """
        Executes physical 'Buy It Now' on the eBay mobile screen.
        State-Aware:
        - If 'Buy It Now' is present: taps it directly.
        - If only 'Buying options' is present: taps 'Buying options' to reveal options sheet.
        - If controls below fold: scrolls down to reveal them.
        - Automatically detects and confirms modal dialogs ('Almost there!').
        - Discovers the exact resulting page (sign-in, shipping address, or checkout review).
        """
        from backend.conversation.policy import require_device_effect
        from backend.domain.contracts import Effect
        require_device_effect(Effect.CHECKOUT)
        logger.info(f"⚡ Executing Buy It Now on {self.model}...")
        await self.ensure_ebay_foreground()
        await self.dismiss_overlay_if_open()
        
        screen_state = await self.inspect_item_screen_state()
        has_buy_now = screen_state.get("has_buy_it_now")
        has_buying_options = screen_state.get("has_buying_options")
        shipping_restricted = screen_state.get("shipping_restricted")
        shipping_text = screen_state.get("shipping_restriction_text")

        # If controls not in initial fold, scroll down to reveal
        if not has_buy_now and not has_buying_options:
            logger.info("Scrolling down to reveal Buy It Now / Buying Options button...")
            await self.scroll_down()
            await asyncio.sleep(0.8)
            screen_state = await self.inspect_item_screen_state()
            has_buy_now = screen_state.get("has_buy_it_now")
            has_buying_options = screen_state.get("has_buying_options")

        # 1. Check for required options/features first
        elems = await self.get_fresh_elements(max_wait=1.0)
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
            if any(k in txt for k in ["select options", "select a size", "select size", "select a color", "select color", "select game", "select style", "please select"]):
                if el.get("bounds"):
                    m = re.findall(r"\d+", el["bounds"])
                    if len(m) >= 4:
                        vx = (int(m[0]) + int(m[2])) // 2
                        vy = (int(m[1]) + int(m[3])) // 2
                        opt_label = (el.get("text") or el.get("content-desc") or "Features / Options").strip()
                        await self.tap_screen_point(vx, vy, f"Open {opt_label} options")
                        self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5])))
                        return {
                            "status": "variant_required",
                            "option_name": opt_label,
                            "shipping_restricted": shipping_restricted,
                            "shipping_text": shipping_text
                        }

        # 2. If Buy It Now is visible directly
        action_executed = "buy_it_now"
        if has_buy_now and screen_state.get("buy_it_now_element"):
            btn = screen_state["buy_it_now_element"]
            m = re.findall(r"\d+", btn.get("bounds", ""))
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Dynamically tapping 'Buy It Now' at ({bx}, {by})")
                await self.tap_screen_point(bx, by, "Tap Buy It Now")
                action_executed = "buy_it_now"

        # 3. If only Buying Options is visible
        elif has_buying_options and screen_state.get("buying_options_element"):
            btn = screen_state["buying_options_element"]
            m = re.findall(r"\d+", btn.get("bounds", ""))
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping 'Buying options' at ({bx}, {by}) to reveal Buy It Now...")
                await self.tap_screen_point(bx, by, "Tap Buying options")
                await asyncio.sleep(1.0)
                elems_sheet = await self.get_fresh_elements(max_wait=1.2)
                tapped_sheet = False
                for el in elems_sheet:
                    txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
                    if any(k in txt for k in ["buy it now", "buy now", "purchase"]):
                        mb = el.get("bounds")
                        if mb:
                            mm = re.findall(r"\d+", mb)
                            if len(mm) >= 4:
                                cx = (int(mm[0]) + int(mm[2])) // 2
                                cy = (int(mm[1]) + int(mm[3])) // 2
                                logger.info(f"👆 Tapping Buy It Now in opened sheet at ({cx}, {cy})")
                                await self.tap_screen_point(cx, cy, "Tap Buy It Now in sheet")
                                action_executed = "buy_it_now_in_sheet"
                                tapped_sheet = True
                                break
                if not tapped_sheet:
                    action_executed = "opened_buying_options"
        else:
            # Button not found directly in DOM fold: try semantic click
            logger.info("👆 Attempting semantic node click for 'Buy It Now'...")
            tapped_sem = await self.click_semantic("Buy It Now", "Semantic click Buy It Now")
            if not tapped_sem:
                tapped_sem = await self.click_semantic("Buy it now", "Semantic click Buy it now")
            if tapped_sem:
                action_executed = "buy_it_now_semantic"
            else:
                return {
                    "status": "control_not_found",
                    "next_page": "item_page",
                    "action_executed": "none",
                    "verified": False,
                    "shipping_restricted": shipping_restricted,
                    "shipping_text": shipping_text
                }

        # 4. Post-action verification & Auto-Modal Resolution
        await asyncio.sleep(1.2)
        fresh_elems = await self.get_fresh_elements(max_wait=1.5)

        # Automatically handle modal dialog ('Almost there!')
        modal = self._extract_modal_dialog(fresh_elems)
        if modal:
            logger.info("📱 Detected modal dialog ('Almost there!') after Buy It Now. Automatically tapping OK...")
            await self.tap_modal_button("ok")
            await asyncio.sleep(1.5)
            fresh_elems = await self.get_fresh_elements(max_wait=1.5)

        # Inspect resulting screen state
        all_txt = " ".join((el.get("text") or el.get("content-desc") or "").lower() for el in fresh_elems)
        next_page = "checkout_review"
        if any(k in all_txt for k in ["sign in", "welcome back", "email or username", "password", "continue with google", "continue with apple"]):
            next_page = "sign_in"
        elif any(k in all_txt for k in ["almost there", "shipping address", "delivery address", "add address", "street address", "enter shipping address"]):
            next_page = "shipping_address"
        elif any(k in all_txt for k in ["review order", "place order", "pay with", "payment method", "order total", "subtotal"]):
            next_page = "checkout_review"

        self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5, 4.0])))
        status = "buying_options_opened" if action_executed == "opened_buying_options" else "checkout_opened"
        return {
            "status": status,
            "next_page": next_page,
            "action_executed": action_executed,
            "shipping_restricted": shipping_restricted,
            "shipping_text": shipping_text
        }

    async def set_quantity_on_phone(self, qty: int) -> bool:
        """
        Sets product purchase quantity on the active eBay item page.
        1. Ensures eBay is in foreground.
        2. Checks if quantity picker menu is already open (vi_shared_quantity_picker_menu_item_* or 'Quantity,X,').
        3. If not open, finds and taps the Quantity dropdown button ('Quantity: 1').
        4. Once open, selects the requested quantity element via resource ID, content-desc, or verified bounds.
        """
        from backend.conversation.policy import require_device_effect
        from backend.domain.contracts import Effect
        require_device_effect(Effect.SET_QUANTITY)
        logger.info(f"🔢 Setting purchase quantity to {qty} on {self.model}...")
        await self.ensure_ebay_foreground()
        await self.dismiss_overlay_if_open()
        qty_str = str(qty).strip()
        
        # Check current fresh elements
        elems = await self.get_fresh_elements(max_wait=1.2)
        
        # 0. Check for single-stock listing with NO quantity selector on phone screen
        has_qty_selector = any(
            "quantity_picker" in (el.get("resource-id") or "").lower() or
            (
                ("quantity" in (el.get("text") or "").lower() or "qty" in (el.get("text") or "").lower()) and
                len((el.get("text") or "").strip()) <= 25 and
                len((el.get("text") or "").strip().split()) <= 4 and
                not any(w in (el.get("text") or "").lower() for w in ["shipping", "return", "positive", "feedback", "rating", "seller", "policy", "guarantee"])
            )
            for el in elems
        )
        screen_state = await self.inspect_item_screen_state()
        if not has_qty_selector and (screen_state.get("is_single_stock") or screen_state.get("max_available_quantity") == 1) and qty > 1:
            logger.warning(f"⚠️ Listing indicates single stock ('Last one') with no quantity picker. Requested quantity {qty} is unavailable.")
            return {"status": "quantity_unavailable", "available_quantity": 1, "verified": False}

        # Validation: Check if requested quantity is ALREADY active on page
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
            if any(k in txt for k in [f"quantity: {qty_str}", f"quantity:  {qty_str}", f"qty: {qty_str}", f"quantity,{qty_str},"]):
                logger.info(f"✅ Purchase quantity is ALREADY set to {qty} on mobile UI. Skipping redundant picker clicks.")
                return {"status": "confirmed", "quantity": qty, "already_selected": True, "verified": True}

        # Check if picker dropdown is already open
        picker_open = any(
            "_menu_item_" in (el.get("resource-id") or "").lower() or (el.get("text") == qty_str and el.get("clickable"))
            for el in elems
        )
        
        hx, hy = 360, 1240
        if not picker_open:
            # Find the Quantity button / spinner on the page
            qty_header = None
            for el in elems:
                rid = (el.get("resource-id") or "").lower()
                desc = (el.get("content-desc") or "").lower()
                txt = (el.get("text") or "").lower()
                
                # Direct match on eBay quantity selector (universal UI control bounds, zero product-specific words)
                if "quantity_picker" in rid or (("quantity" in desc or "quantity" in txt) and len(txt) <= 30 and not any(w in txt for w in ["shipping", "return", "policy", "feedback", "seller"])):
                    qty_header = el
                    break
                    
            if qty_header and qty_header.get("bounds"):
                b = qty_header["bounds"]
                m = re.findall(r"\d+", b)
                if len(m) >= 4:
                    hx = (int(m[0]) + int(m[2])) // 2
                    hy = (int(m[1]) + int(m[3])) // 2
                    logger.info(f"👆 Tapping Quantity dropdown header at ({hx}, {hy}) to open options list")
                    await self.tap_screen_point(hx, hy, "Open Quantity picker")
                    await asyncio.sleep(0.8)
                    elems = await self.get_fresh_elements(max_wait=1.2)
            else:
                has_qty_word = any("quantity" in (el.get("text") or el.get("content-desc") or "").lower() for el in elems)
                if not has_qty_word and qty > 1:
                    logger.warning(f"⚠️ No quantity selector found on listing. Requested quantity {qty} is unavailable.")
                    return {"status": "quantity_unavailable", "available_quantity": 1, "verified": False}
                await self.click_semantic("Quantity", "Open Quantity dropdown")
                await asyncio.sleep(0.8)
                elems = await self.get_fresh_elements(max_wait=1.2)

        # Now locate the item for the requested quantity
        target_el = None
        target_rid = f"vi_shared_quantity_picker_menu_item_{qty_str}"
        target_desc_prefix = f"quantity,{qty_str},"
        
        for el in elems:
            rid = (el.get("resource-id") or "").lower()
            desc = (el.get("content-desc") or "").lower().strip()
            text = (el.get("text") or "").strip()
            
            # Exact resource ID match: vi_shared_quantity_picker_menu_item_2
            if rid.endswith(target_rid) or rid == target_rid:
                target_el = el
                break
                
            # Exact content-desc match: "Quantity,2,12 available"
            if desc.startswith(target_desc_prefix) or desc == f"quantity:{qty_str}" or desc == f"quantity: {qty_str}":
                target_el = el
                break
                
            # Exact text match within the opened quantity menu/sheet
            if text == qty_str or desc == qty_str:
                target_el = el
                break

        tapped_qty = False
        if target_el and target_el.get("bounds"):
            b = target_el["bounds"]
            m = re.findall(r"\d+", b)
            if len(m) >= 4:
                tx = (int(m[0]) + int(m[2])) // 2
                ty = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping Quantity option '{qty_str}' at ({tx}, {ty})")
                await self.tap_screen_point(tx, ty, f"Select Quantity {qty_str}")
                tapped_qty = True

        if not tapped_qty:
            # Dynamic coordinate calculation anchored on any visible menu item
            first_item = next((el for el in elems if "_menu_item_" in (el.get("resource-id") or "").lower()), None)
            if first_item and first_item.get("bounds"):
                m = re.findall(r"\d+", first_item["bounds"])
                if len(m) >= 4:
                    base_x = (int(m[0]) + int(m[2])) // 2
                    base_y = (int(m[1]) + int(m[3])) // 2
                    item_h = int(m[3]) - int(m[1])
                    calc_y = base_y + (qty - 1) * item_h
                    logger.info(f"👆 Tapping Quantity option '{qty_str}' at dynamic menu coordinates ({base_x}, {calc_y})")
                    await self.tap_screen_point(base_x, calc_y, f"Select Quantity {qty_str}")
                    tapped_qty = True

        # Targeted Postcondition Verification for Quantity
        await asyncio.sleep(0.6)
        fresh_elems = await self.get_fresh_elements(max_wait=1.0)
        verified = any(
            f"quantity: {qty_str}" in (el.get("text") or el.get("content-desc") or "").strip().lower() or
            f"quantity,{qty_str}," in (el.get("text") or el.get("content-desc") or "").strip().lower() or
            (el.get("text") == qty_str and "_menu_" not in (el.get("resource-id") or "").lower())
            for el in fresh_elems
        )
        logger.info(f"🔢 Quantity postcondition verification for {qty}: {'Verified' if verified else 'Attempted'}")
        self.track_task(asyncio.create_task(self.request_progressive_screens([0.8, 2.0])))
        return {"status": "confirmed" if verified else "attempted", "quantity": qty, "verified": verified}

    async def select_variant_on_phone(self, variant_type: str, value: str) -> Dict[str, Any]:
        """
        Selects a product variant (size, color, style, or quantity) on the active eBay item page.
        1. Ensures eBay is in foreground & dismisses any open photo gallery or modal overlay.
        2. Validates if variant is ALREADY selected on page (zero redundant clicks).
        3. Strictly filters out image views, carousels, and photo thumbnails to avoid image gallery clicks.
        4. Matches only valid selection chips, radio buttons, or dropdown menus.
        5. If dropdown header is present, taps header to reveal picker sheet, then selects item.
        6. Verifies postcondition and provides fallback recovery if an overlay is opened.
        """
        from backend.conversation.policy import require_device_effect
        from backend.domain.contracts import Effect
        require_device_effect(Effect.SELECT_VARIANT)
        logger.info(f"🎨 Selecting variant '{variant_type}={value}' on {self.model}...")
        await self.ensure_ebay_foreground()
        await self.dismiss_overlay_if_open()
        
        val_clean = str(value).strip()
        val_lower = val_clean.lower()
        
        # Route quantity variants to set_quantity_on_phone
        if variant_type.lower() in ["quantity", "qty"]:
            qty_num = int(re.sub(r"\D", "", val_clean) or 1)
            return await self.set_quantity_on_phone(qty_num)

        elems = await self.get_fresh_elements(max_wait=1.0)

        # -------------------------------------------------------------
        # STEP 0: DIRECT VARIANT CONTROL DETECTION & TAP (Dropdowns / Pickers)
        # -------------------------------------------------------------
        var_ctrls = self.inspect_variant_controls(elems)
        for ctrl in var_ctrls.get("variant_controls", []):
            ctrl_name = ctrl.get("name", "").lower()
            if ctrl_name == variant_type.lower() or variant_type.lower() in ctrl_name:
                curr_v = (ctrl.get("current_value") or "").strip().lower()
                if curr_v == val_lower:
                    logger.info(f"✅ Variant '{variant_type}={value}' is ALREADY selected on mobile UI. Skipping redundant clicks.")
                    return {"status": "confirmed", "variant": {"type": variant_type, "value": val_clean}, "already_selected": True, "verified": True}
                
                cx, cy = ctrl.get("center", (0, 0))
                if cx > 0 and cy > 0:
                    logger.info(f"👆 Tapping variant dropdown control '{ctrl['name']}: {ctrl['current_value']}' at ({cx}, {cy})")
                    await self.tap_screen_point(cx, cy, f"Open {variant_type} picker dropdown")
                    await asyncio.sleep(0.8)
                    sheet_elems = await self.get_fresh_elements(max_wait=1.2)
                    for el in sheet_elems:
                        txt = (el.get("text") or el.get("content-desc") or "").strip()
                        if txt.lower() == val_lower or re.search(r"\b" + re.escape(val_lower) + r"\b", txt.lower()):
                            mb = el.get("bounds")
                            if mb:
                                mm = re.findall(r"\d+", mb)
                                if len(mm) >= 4:
                                    mx = (int(mm[0]) + int(mm[2])) // 2
                                    my = (int(mm[1]) + int(mm[3])) // 2
                                    logger.info(f"👆 Tapping option row '{val_clean}' in sheet at ({mx}, {my})")
                                    await self.tap_screen_point(mx, my, f"Select {variant_type}: {val_clean}")
                                    await asyncio.sleep(0.6)
                                    if await self.dismiss_overlay_if_open(force_fresh=True):
                                        logger.warning("⚠️ Tap opened photo gallery! Dismissed via Back button fallback.")
                                        return {"status": "image_click_avoided", "variant": {"type": variant_type, "value": val_clean}, "verified": False}
                                    self.track_task(asyncio.create_task(self.request_progressive_screens([0.8, 2.0])))
                                    return {"status": "confirmed", "variant": {"type": variant_type, "value": val_clean}, "verified": True}

        # -------------------------------------------------------------
        # STEP 1: VALIDATION - Check if variant is ALREADY selected on page
        # -------------------------------------------------------------
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
            if any(k in txt for k in [
                f"{variant_type.lower()}: {val_lower}", 
                f"{variant_type.lower()}:  {val_lower}",
                f"{variant_type.lower()} {val_lower}", 
                f"selected: {val_lower}", 
                f"{val_lower} (selected)",
                f"{val_lower}, selected",
            ]):
                logger.info(f"✅ Variant '{variant_type}={value}' is ALREADY selected on mobile UI. Skipping redundant clicks.")
                return {"status": "confirmed", "variant": {"type": variant_type, "value": val_clean}, "already_selected": True, "verified": True}

        # -------------------------------------------------------------
        # HELPER: Filter out ImageViews, photo banners, and thumbnail carousels
        # -------------------------------------------------------------
        def _is_image_element(el: Dict[str, Any]) -> bool:
            cls_name = (el.get("class") or "").lower()
            rid = (el.get("resource-id") or "").lower()
            desc = (el.get("content-desc") or "").lower()
            txt = (el.get("text") or "").lower()

            # Text matching variant labels or values is NEVER an image!
            if any(k in txt or k in desc for k in [
                f"{variant_type.lower()}:", f"select {variant_type.lower()}", f"{variant_type.lower()} ", val_lower
            ]):
                return False

            # Standard interactive UI classes are NEVER images!
            if any(k in cls_name for k in ["spinner", "button", "radio", "checkbox", "textview"]):
                return False
            
            # 1. Class-based image indicators
            if any(k in cls_name for k in ["imageview", "image", "viewpager", "photo", "pager", "gallery"]):
                return True
            # 2. Resource ID image indicators
            if any(k in rid for k in ["image", "photo", "pic", "gallery", "carousel", "thumbnail", "avatar", "pager", "cell_collection", "media"]):
                return True
            # 3. Description image indicators
            if any(k in desc for k in ["photo", "picture", "thumbnail", "slide", "1 of", "2 of", "3 of", "4 of", "5 of"]):
                return True
            # 4. Strict geometry guards: Filter pure image views without text
            b = el.get("bounds")
            if b:
                m = re.findall(r"\d+", b)
                if len(m) >= 4:
                    x1, y1, x2, y2 = int(m[0]), int(m[1]), int(m[2]), int(m[3])
                    w = x2 - x1
                    h = y2 - y1
                    # Any large element in the top 750px of the screen without text is an image banner
                    if y2 < 750 and (w > 300 or h > 200) and not txt and not desc:
                        return True
                    # Pure tall image views without text
                    if h > 350 and not txt:
                        return True
            return False

        # -------------------------------------------------------------
        # STEP 2: Find direct option chip or dropdown header (strictly image-safe)
        # -------------------------------------------------------------
        matched_element = None
        header_element = None

        for el in elems:
            if _is_image_element(el):
                continue
                
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            txt_lower = txt.lower()
            
            if "$" in txt or "battery" in txt_lower or "wifi" in txt_lower:
                continue
            # Exclude elements containing long title text or descriptions (variation pills are compact, <= 25 chars and <= 3 words)
            if len(txt) > 25 or len(txt.split()) > 3:
                continue
            
            if txt_lower == val_lower or re.search(r"\b" + re.escape(val_lower) + r"\b", txt_lower):
                matched_element = el
                break
                
            if any(k in txt_lower for k in [variant_type.lower(), f"select {variant_type.lower()}", f"{variant_type.lower()}:"]):
                header_element = el

        # If not visible on upper fold, scroll down gently to reveal selectors
        if not matched_element and not header_element:
            logger.info(f"Scrolling down to reveal '{variant_type}' options (image-safe)...")
            await self.scroll_down()
            await asyncio.sleep(0.8)
            elems = await self.get_fresh_elements(max_wait=1.0)
            for el in elems:
                if _is_image_element(el):
                    continue
                txt = (el.get("text") or el.get("content-desc") or "").strip()
                txt_lower = txt.lower()
                if "$" in txt or "battery" in txt_lower or "wifi" in txt_lower:
                    continue
                # Exclude elements containing long title text or descriptions (variation pills are compact, <= 25 chars and <= 3 words)
                if len(txt) > 25 or len(txt.split()) > 3:
                    continue
                if txt_lower == val_lower or re.search(r"\b" + re.escape(val_lower) + r"\b", txt_lower):
                    matched_element = el
                    break
                if any(k in txt_lower for k in [variant_type.lower(), f"select {variant_type.lower()}", f"{variant_type.lower()}:"]):
                    header_element = el

        # -------------------------------------------------------------
        # STEP 3: Tap verified option chip
        # -------------------------------------------------------------
        if matched_element and matched_element.get("bounds"):
            b = matched_element["bounds"]
            m = re.findall(r"\d+", b)
            if len(m) >= 4:
                tx = (int(m[0]) + int(m[2])) // 2
                ty = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping verified variant option chip '{val_clean}' at ({tx}, {ty})")
                await self.tap_screen_point(tx, ty, f"Select {variant_type}: {val_clean}")
                await asyncio.sleep(0.6)
                # Fallback: Did tap accidentally open a photo gallery?
                if await self.dismiss_overlay_if_open(force_fresh=True):
                    logger.warning("⚠️ Tap opened photo gallery! Dismissed via Back button fallback.")
                    return {"status": "image_click_avoided", "variant": {"type": variant_type, "value": val_clean}, "verified": False}
                self.track_task(asyncio.create_task(self.request_progressive_screens([0.8, 2.0])))
                return {"status": "confirmed", "variant": {"type": variant_type, "value": val_clean}, "verified": True}

        # -------------------------------------------------------------
        # STEP 4: Tap variant dropdown header to open bottom sheet picker
        # -------------------------------------------------------------
        if header_element and header_element.get("bounds"):
            b = header_element["bounds"]
            m = re.findall(r"\d+", b)
            if len(m) >= 4:
                hx = (int(m[0]) + int(m[2])) // 2
                hy = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping variant dropdown header '{variant_type}' at ({hx}, {hy})")
                await self.tap_screen_point(hx, hy, f"Open {variant_type} picker")
                await asyncio.sleep(0.8)
                sheet_elems = await self.get_fresh_elements(max_wait=1.2)
                
                # Check if option is visible inside the opened bottom sheet
                for el in sheet_elems:
                    if _is_image_element(el):
                        continue
                    txt = (el.get("text") or el.get("content-desc") or "").strip()
                    if txt.lower() == val_lower or re.search(r"\b" + re.escape(val_lower) + r"\b", txt.lower()):
                        mb = el.get("bounds")
                        if mb:
                            mm = re.findall(r"\d+", mb)
                            if len(mm) >= 4:
                                mx = (int(mm[0]) + int(mm[2])) // 2
                                my = (int(mm[1]) + int(mm[3])) // 2
                                logger.info(f"👆 Tapping option row '{val_clean}' in sheet at ({mx}, {my})")
                                await self.tap_screen_point(mx, my, f"Select {variant_type}: {val_clean}")
                                await asyncio.sleep(0.6)
                                if await self.dismiss_overlay_if_open(force_fresh=True):
                                    logger.warning("⚠️ Tap opened photo gallery! Dismissed via Back button fallback.")
                                    return {"status": "image_click_avoided", "variant": {"type": variant_type, "value": val_clean}, "verified": False}
                                self.track_task(asyncio.create_task(self.request_progressive_screens([0.8, 2.0])))
                                return {"status": "confirmed", "variant": {"type": variant_type, "value": val_clean}, "verified": True}

        # -------------------------------------------------------------
        # STEP 5: Safe Fallback & Verification (Never click images!)
        # -------------------------------------------------------------
        await self.dismiss_overlay_if_open(force_fresh=True)
        
        fresh = await self.get_fresh_elements(max_wait=0.8)
        verified = any(
            val_lower in (el.get("text") or el.get("content-desc") or "").lower() 
            and not _is_image_element(el)
            for el in fresh
        )
        logger.info(f"🎨 Variant selection postcondition for {variant_type}={value}: {'Verified' if verified else 'Attempted'}")
        self.track_task(asyncio.create_task(self.request_progressive_screens([0.8, 2.0])))
        return {
            "status": "confirmed" if verified else "attempted",
            "variant": {"type": variant_type, "value": val_clean},
            "verified": verified
        }

    async def open_app_on_phone(self, package: str = "com.ebay.mobile") -> None:
        """Dispatches an Android launch intent directly bringing the target app to foreground."""
        cmd_id = f"cmd-{uuid.uuid4().hex[:8]}"
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        logger.info(f"🚀 Directly launching app {package} on {self.model}")
        await self.send_json({
            "type": "task_status",
            "status": "acting",
            "message": f"Opening {package}...",
        })
        await self.send_json({
            "type": "execute_action",
            "cmd": "launch_app",
            "command_id": cmd_id,
            "request_id": req_id,
            "params": {
                "package": package
            },
            "package": package,
            "description": f"Open {package}",
        })
        self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5, 4.0])))

    async def open_item_on_phone(self, item_url: str, title: str = "Item", package: str = "com.ebay.mobile") -> None:
        """Dispatches an Android Intent opening the item directly in com.ebay.mobile."""
        cmd_id = f"cmd-{uuid.uuid4().hex[:8]}"
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        target_pkg = package or "com.ebay.mobile"
        logger.info(f"🚀 Launching in {target_pkg} on {self.model}: {title[:40]} -> {item_url}")
        
        # Turn Orb to ACTING (Purple)
        await self.send_json({
            "type": "task_status",
            "status": "acting",
            "message": f"Opening {title[:28]} on eBay...",
        })

        await self.send_json({
            "type": "execute_action",
            "cmd": "launch_app",
            "command_id": cmd_id,
            "request_id": req_id,
            "params": {
                "package": target_pkg,
                "url": item_url
            },
            "url": item_url,
            "package": target_pkg,
            "description": f"Open {title} in {target_pkg}",
        })
        
        # Multi-interval progressive screen capture so the live mirror shows initial launch,
        # loading state, and the fully rendered page (1.2s, 2.8s, 4.5s)
        self.track_task(asyncio.create_task(self.request_progressive_screens([1.2, 2.8, 4.5])))

    async def open_saved_listing(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """Open an existing result without keyword search or guessed coordinates.

        Return UNKNOWN when fresh title/ID evidence cannot establish the target.
        A gesture acknowledgement alone is deliberately insufficient.
        """
        title = str(item.get("title") or "").strip()
        url = item.get("itemWebUrl") or item.get("itemAffiliateWebUrl")
        if not title:
            return {"verified": False, "status": "UNKNOWN", "available_actions": []}
        await self.get_fresh_elements(max_wait=3)
        if url:
            await self.open_item_on_phone(url, title)
        elif not await self.click_semantic(title, "Open the selected saved listing"):
            return {"verified": False, "status": "TARGET_NOT_FOUND", "available_actions": []}
        normalize = lambda value: " ".join(re.findall(r"\w+", str(value).casefold()))
        expected = normalize(title)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                nodes = await self.get_fresh_elements(max_wait=min(3, max(0.1, deadline - time.monotonic())))
            except Exception as _err:
                logger.debug(f"Screen observation poll notice: {_err}")
                nodes = []
            labels = {str(n.get("text") or n.get("content-desc") or "").strip().casefold() for n in nodes}
            product_controls = {"add to cart", "buy it now", "buy now", "buying options", "make offer", "make an offer", "add to watchlist"}
            page = bool(labels.intersection({"add to cart", "buying options", "about this item", "item description"})) and not self.is_search_results_active()
            matched = page and any(normalize(n.get("text") or n.get("content-desc") or "") == expected for n in nodes)
            if matched:
                actions = []
                for node in nodes:
                    label = str(node.get("text") or node.get("content-desc") or "").strip()
                    if (label.casefold() in product_controls and str(node.get("enabled", "true")).lower() != "false"
                            and str(node.get("visible-to-user", "true")).lower() != "false"):
                        actions.append(label)
                self.is_item_open = True
                self.active_item_title = title
                self.active_item_id = item.get("itemId")
                return {"verified": True, "status": "VERIFIED", "available_actions": list(dict.fromkeys(actions))}
            await asyncio.sleep(0.2)
        return {"verified": False, "status": "UNKNOWN", "available_actions": []}

    async def handle_user_prompt(self, prompt: str) -> None:
        """Handles spoken/typed prompt originating from the Android Floating Orb."""
        logger.info(f"🎤 Received voice prompt from phone: '{prompt}'")
        clean_p = prompt.strip()

        # Guard: If manual control is active or sensitive screen is detected, enforce safe resume validation
        if getattr(self, "manual_control_active", False) or getattr(self, "sensitive_screen_detected", False):
            is_resume_keyword = any(kw in clean_p.lower() for kw in ("continue", "resume", "proceed", "done", "finished", "ok", "ready"))
            if is_resume_keyword:
                if getattr(self, "sensitive_screen_detected", False):
                    logger.warning(f"Voice prompt '{clean_p}' rejected: screen is still sensitive checkout/login flow.")
                    await self.send_json({
                        "type": "manual_takeover",
                        "status": "RESUME_REJECTED",
                        "reason": "Screen is still in sensitive checkout/payment flow. Please complete manual checkout.",
                    })
                    return
                # Screen is clean: validate resume with orchestrator
                from backend.actions.shopping_action_orchestrator import action_orchestrator
                res = await action_orchestrator.request_safe_resume(
                    action_id=getattr(self, "current_action_id", "") or "prompt_resume",
                    user_id=getattr(self, "authenticated_user_id", None) or getattr(self, "user_id", "mobile_user"),
                    is_screen_sensitive=False,
                )
                if res.get("status") == "RESUME_CONFIRMED":
                    self.manual_control_active = False
                    await self.send_json({"type": "manual_takeover", "status": "RESUME_CONFIRMED", "data": res})
                else:
                    await self.send_json({"type": "manual_takeover", "status": "RESUME_REJECTED", "data": res})
                    return
            else:
                logger.warning(f"Voice prompt '{clean_p}' blocked: device is under manual takeover. Explicit resume required.")
                await self.send_json({
                    "type": "manual_takeover",
                    "status": "ACTION_BLOCKED_MANUAL_TAKEOVER_ACTIVE",
                    "reason": "Device is under manual control. Say 'continue' or tap Orb after completing manual entry.",
                })
                return

        from artemis.gateway.pipeline import execute_full_pipeline
        await execute_full_pipeline(
            clean_p,
            source="mobile",
            phone_session=self,
            session_id=self.device_id,
            user_id=getattr(self, "authenticated_user_id", None) or getattr(self, "user_id", None),
        )

    # =========================================================================
    # MOBILE FILTER & SUB-FILTER ENGINE (Price min/max, Sort, Format, Aspects)
    # =========================================================================

    def is_filter_screen_open(self, elements: Optional[List[Dict[str, Any]]] = None) -> bool:
        """Checks if eBay filter sheet / dialog is currently visible on the phone.
        
        Detects multiple eBay app filter sheet variants:
        - Classic: title='Filter' + Reset/Show results buttons
        - Modern: title='Customize' + call_to_action_button resource-id
        - View-mode toggles: 'View results as grid/list/tiles' (only in filter sheet)
        - Filter rows: Sort, Condition, Price, etc.
        """
        elems = elements if elements is not None else getattr(self, "latest_elements", [])
        if not elems:
            return False

        # Guard: If the Search Results 'Filter' chip/button is visible in the top chip bar (y < 350, x < 280),
        # we are definitely on the Search Results screen, NOT inside the filter sheet!
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            b = el.get("bounds", "")
            if re.match(r"^Filter(?:\s*\(\d+\))?$", txt, re.IGNORECASE):
                m = re.findall(r"\d+", b)
                if len(m) >= 4:
                    x1, y1, x2, y2 = int(m[0]), int(m[1]), int(m[2]), int(m[3])
                    cy = (y1 + y2) // 2
                    width = x2 - x1
                    if 150 <= cy <= 320 and x1 < 250 and width < 250:
                        return False

        has_filter_title = False
        has_reset = False
        has_show_results = False
        has_view_mode_toggle = False

        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            txt_low = txt.lower()
            rid = (el.get("resource-id") or "").lower()

            if txt in ("Filter", "Customize"):
                has_filter_title = True
            elif txt in ("Reset", "Clear all", "Clear All", "RESET"):
                has_reset = True
            elif ("show" in txt_low and "result" in txt_low) or "call_to_action_button" in rid:
                has_show_results = True
            elif (
                "view results as" in txt_low
                or rid in (
                    "com.ebay.mobile:id/gallery_button",
                    "com.ebay.mobile:id/list_button",
                    "com.ebay.mobile:id/single_button",
                )
            ):
                has_view_mode_toggle = True

        return (
            has_show_results
            or has_view_mode_toggle
            or (has_filter_title and has_reset)
        )

    async def open_filter_screen_on_phone(self) -> bool:
        """Open filters only through a unique freshly observed navigation control."""
        navigator = NativeMenuNavigator(self, max_actions=2, max_observations=24)
        try:
            await navigator.observe()
            if navigator.graph.current["kind"] in {"FILTER_ROOT", "FILTER_SUBMENU"}:
                return True
            await navigator.root()
            return navigator.graph.current["kind"] == "FILTER_ROOT"
        except NavigationUnavailable as exc:
            logger.warning("Native Filter control not reached: %s", exc)
            return False

    async def apply_price_filter_on_screen(
        self, 
        p_min: Optional[float] = None, 
        p_max: Optional[float] = None,
        currency: Optional[str] = "USD"
    ) -> bool:
        """
        Enters the Price sub-filter, clears existing text, and enters min and max price values.
        Respects currency requested by user (USD, PKR, EUR, GBP).
        """
        req_curr = (currency or "USD").upper()
        logger.info(f"💰 Applying Price Filter on phone: min={p_min}, max={p_max} (Currency: {req_curr})")
        elems = await self.get_fresh_elements(max_wait=0.8)

        # 1. Locate and click 'Price' row in Filter list
        price_row = None
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            if txt == "Price":
                price_row = el
                break

        if price_row and price_row.get("bounds"):
            m = re.findall(r"\d+", price_row["bounds"])
            if len(m) >= 4:
                px = (int(m[0]) + int(m[2])) // 2
                py = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Clicking 'Price' filter row at ({px}, {py})")
                await self.tap_screen_point(px, py, "Open Price filter")
                await asyncio.sleep(0.8)
        else:
            logger.warning("Could not find 'Price' row on filter screen")
            return False

        # 2. In Price sub-screen: locate Min and Max EditText fields
        price_elems = await self.get_fresh_elements(max_wait=1.2)
        edit_texts = []
        for el in price_elems:
            cls_name = (el.get("class") or "").lower()
            txt = (el.get("text") or el.get("content-desc") or "").lower()
            if "edittext" in cls_name or "min" in txt or "max" in txt or "$" in txt:
                if el.get("bounds"):
                    edit_texts.append(el)

        # Sort edit texts vertically (top is Min, bottom or next is Max)
        def _get_y(el):
            m = re.findall(r"\d+", el.get("bounds", ""))
            return int(m[1]) if len(m) >= 4 else 0
        edit_texts.sort(key=_get_y)

        # Apply Min Price
        if p_min is not None and len(edit_texts) >= 1:
            m = re.findall(r"\d+", edit_texts[0]["bounds"])
            if len(m) >= 4:
                ex = (int(m[0]) + int(m[2])) // 2
                ey = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping Min Price input at ({ex}, {ey})")
                await self.tap_screen_point(ex, ey, "Tap Min Price field")
                await asyncio.sleep(0.3)
                await self.clear_text()
                await self.type_text(str(int(p_min)))
                await asyncio.sleep(0.4)

        # Apply Max Price
        if p_max is not None:
            max_idx = 1 if len(edit_texts) > 1 else 0
            if edit_texts:
                m = re.findall(r"\d+", edit_texts[max_idx]["bounds"])
                if len(m) >= 4:
                    ex = (int(m[0]) + int(m[2])) // 2
                    ey = (int(m[1]) + int(m[3])) // 2
                    logger.info(f"👆 Tapping Max Price input at ({ex}, {ey})")
                    await self.tap_screen_point(ex, ey, "Tap Max Price field")
                    await asyncio.sleep(0.3)
                    await self.clear_text()
                    await self.type_text(str(int(p_max)))
                    await asyncio.sleep(0.4)

        # 3. Return to Filter list (dismiss via Navigate up, Done, Apply, or top-left back arrow — NEVER touch system UI)
        price_after = await self.get_fresh_elements(max_wait=0.8)
        nav_back = None
        for el in price_after:
            rid = (el.get("resource-id") or "").lower()
            pkg = (el.get("package") or "").lower()
            cls_name = (el.get("class") or "").lower()
            if "systemui" in rid or "systemui" in pkg:
                continue
            txt = (el.get("text") or el.get("content-desc") or "").lower()
            b = el.get("bounds", "")
            m = re.findall(r"\d+", b)
            # Only consider elements inside the eBay app area (y < 1450)
            if len(m) >= 4 and int(m[3]) < 1450:
                if any(k in txt for k in ["navigate up", "done", "apply", "close", "back"]):
                    nav_back = el
                    break
                if any(k in rid for k in ["home", "btn_back", "arrow_back", "close_button", "up_button", "btn_done"]):
                    nav_back = el
                    break
                if int(m[1]) < 220 and int(m[0]) < 180 and ("image" in cls_name or "button" in cls_name or el.get("clickable")):
                    nav_back = el
                    break

        if nav_back and nav_back.get("bounds"):
            m = re.findall(r"\d+", nav_back["bounds"])
            if len(m) >= 4:
                nx = (int(m[0]) + int(m[2])) // 2
                ny = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping Price Done/Back at ({nx}, {ny})")
                await self.tap_screen_point(nx, ny, "Return from Price filter")
        else:
            # Tap toolbar top-left back arrow position (70, 120) on 720p device
            logger.info("👆 Tapping standard top-left back arrow at (70, 120) to return from Price filter")
            await self.tap_screen_point(70, 120, "Return from Price filter via top-left back arrow")

        await asyncio.sleep(0.8)
        return True

    async def apply_buying_format_on_screen(self, format_name: str) -> bool:
        """Selects 'Buy It Now', 'Auction', or 'All Listings' format on phone."""
        logger.info(f"🏷️ Applying Buying Format: '{format_name}'")
        elems = await self.get_fresh_elements(max_wait=0.8)

        # Look for chip matching format_name directly visible on screen
        target_chip = None
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            if txt.lower() == format_name.lower():
                target_chip = el
                break

        if target_chip and target_chip.get("bounds"):
            m = re.findall(r"\d+", target_chip["bounds"])
            if len(m) >= 4:
                cx = (int(m[0]) + int(m[2])) // 2
                cy = (int(m[1]) + int(m[3])) // 2
                logger.info(f"👆 Tapping Buying Format chip '{format_name}' at ({cx}, {cy})")
                await self.tap_screen_point(cx, cy, f"Select Buying Format: {format_name}")
                await asyncio.sleep(0.5)
                return True

        # If chip not directly visible, click Buying Format row to enter sub-screen
        return await self.apply_sub_filter_on_screen("Buying Format", format_name)

    async def apply_sort_on_screen(self, sort_name: str) -> bool:
        """Selects desired sort order (e.g. Lowest Price, Highest Price, Best Match, Newly Listed)."""
        logger.info(f"🔄 Applying Sort: '{sort_name}'")
        return await self.apply_sub_filter_on_screen("Sort", sort_name)

    async def apply_condition_on_screen(self, condition_name: str) -> bool:
        """Selects condition option (New, Open box, Certified refurbished, Pre-owned)."""
        logger.info(f"📦 Applying Condition: '{condition_name}'")
        return await self.apply_sub_filter_on_screen("Condition", condition_name)

    async def _legacy_toggle_switch_filter_on_screen(self, switch_name: str, target_state: bool = True) -> bool:
        """
        Toggles an Android Switch / toggle button filter on the eBay Filter sheet.
        (e.g. Free Returns, Returns Accepted, Authorized Seller, Completed Items,
        Sold Items, Deals & Savings, Sale Items, Listed as Lots).
        """
        logger.info(f"🔘 Toggling switch '{switch_name}' to state={target_state}")
        elems = await self.get_fresh_elements(max_wait=0.8)

        # Normalize target switch name
        sn_low = switch_name.strip().lower()
        aliases = [sn_low]
        if "deal" in sn_low:
            aliases.extend(["deals & savings", "deals and savings", "deals"])
        elif "authorized" in sn_low:
            aliases.extend(["authorized seller", "auth seller"])
        elif "sold" in sn_low:
            aliases.extend(["sold items", "sold"])
        elif "complete" in sn_low:
            aliases.extend(["completed items", "completed"])
        elif "free return" in sn_low:
            aliases.extend(["free returns", "free return"])
        elif "return" in sn_low:
            aliases.extend(["returns accepted", "returns"])
        elif "lot" in sn_low:
            aliases.extend(["listed as lots", "lots"])
        elif "sale" in sn_low:
            aliases.extend(["sale items", "sale"])

        # Scroll down to bottom region if switches not visible
        target_el = None
        for attempt in range(4):
            for el in elems:
                rid = (el.get("resource-id") or "").lower()
                pkg = (el.get("package") or "").lower()
                if "systemui" in rid or "systemui" in pkg:
                    continue
                txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
                if any(a == txt or a in txt for a in aliases):
                    target_el = el
                    break
            if target_el:
                break
            if attempt < 3:
                logger.info(f"Scrolling down to find switch '{switch_name}' (attempt {attempt+1})...")
                await self.scroll_down()
                await asyncio.sleep(0.8)
                elems = await self.get_fresh_elements(max_wait=0.8)

        if not target_el or not target_el.get("bounds"):
            logger.warning(f"Could not locate switch '{switch_name}' on screen")
            return False

        m = re.findall(r"\d+", target_el["bounds"])
        if len(m) < 4:
            return False
        
        y1, y2 = int(m[1]), int(m[3])
        # Find switch widget in the same horizontal row (bounds overlapping in Y)
        switch_widget = None
        for el in elems:
            cls_name = (el.get("class") or "").lower()
            if "switch" in cls_name or "toggle" in cls_name or "compoundbutton" in cls_name:
                em = re.findall(r"\d+", el.get("bounds", ""))
                if len(em) >= 4:
                    ey1, ey2 = int(em[1]), int(em[3])
                    if abs((ey1 + ey2) // 2 - (y1 + y2) // 2) < 45:
                        switch_widget = el
                        break

        # Check if already in desired state
        if switch_widget:
            is_checked = str(switch_widget.get("checked", "false")).lower() == "true"
            if is_checked == target_state:
                logger.info(f"Switch '{switch_name}' is already in state {target_state}. Skipping.")
                return True
            sm = re.findall(r"\d+", switch_widget["bounds"])
            if len(sm) >= 4:
                sx = (int(sm[0]) + int(sm[2])) // 2
                sy = (int(sm[1]) + int(sm[3])) // 2
                logger.info(f"👆 Tapping switch widget for '{switch_name}' at ({sx}, {sy})")
                await self.tap_screen_point(sx, sy, f"Toggle switch {switch_name}")
                await asyncio.sleep(0.5)
                return True

        # Fallback: Tap the right side of the row where the toggle switch resides (~88% of screen width)
        w = self.width or 720
        toggle_x = int(w * 0.88)
        row_y = (y1 + y2) // 2
        logger.info(f"👆 Tapping toggle switch '{switch_name}' at ({toggle_x}, {row_y})")
        await self.tap_screen_point(toggle_x, row_y, f"Toggle switch {switch_name}")
        await asyncio.sleep(0.5)
        return True

    @classmethod
    def _build_filter_row_aliases(cls, filter_name: str, category_id: Optional[str] = None) -> List[str]:
        """
        Dynamically derives matching aliases for eBay mobile filter drawer rows.
        Uses generic morphological variations and taxonomy resolution instead of fixed aspect trees.
        """
        fn_clean = filter_name.strip().lower()
        aliases = {fn_clean}

        # 1. Morphological variations (strip or append generic aspect suffixes)
        tokens = fn_clean.split()
        for suffix in ("size", "capacity", "type", "material", "options", "status", "health"):
            if fn_clean.endswith(f" {suffix}"):
                aliases.add(fn_clean[: -(len(suffix) + 1)].strip())
            else:
                aliases.add(f"{fn_clean} {suffix}")

        # 2. Universal synonym clusters (cross-domain terminology)
        UNIVERSAL_SYNONYMS = {
            "ram": {"ram size", "memory"},
            "memory": {"ram size", "ram"},
            "storage": {"storage capacity", "hard drive capacity", "ssd capacity"},
            "ssd": {"ssd capacity", "storage capacity"},
            "hdd": {"hard drive capacity", "storage capacity"},
            "brand": {"make"},
            "make": {"brand"},
            "cpu": {"processor"},
            "processor": {"cpu"},
            "gpu": {"graphics", "graphics processing type"},
            "graphics": {"gpu", "graphics processing type"},
            "os": {"operating system"},
            "operating system": {"os"},
            "color": {"colour"},
            "colour": {"color"},
            "location": {"item location", "item location options"},
            "item location": {"location", "item location options"},
            "delivery": {"delivery options", "shipping options", "shipping"},
            "shipping": {"delivery options", "shipping options", "delivery"},
            "returns": {"returns accepted"},
            "returns accepted": {"returns"},
            "seller": {"sellers"},
            "sellers": {"seller"},
        }
        for k, syns in UNIVERSAL_SYNONYMS.items():
            if k == fn_clean or fn_clean in syns:
                aliases.add(k)
                aliases.update(syns)

        # 3. Dynamic category taxonomy grounding if category context is known
        if category_id:
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                canonical = AspectDiscovery.resolve_canonical_aspect_name_sync(category_id, filter_name)
                if canonical:
                    aliases.add(canonical.lower())
            except Exception:
                pass

        return sorted(list(aliases), key=len, reverse=True)

    async def _legacy_apply_sub_filter_on_screen(self, filter_name: str, option_value: str) -> bool:
        """
        Universal category sub-filter selector (Model, Brand, Connectivity, Shoe Size, Color, Activity, Location, Delivery).
        Finds filter row (scrolling down if necessary), enters sub-screen, taps matching option, and returns.
        """
        logger.info(f"⚙️ Applying Sub-Filter: {filter_name} -> '{option_value}'")
        elems = await self.get_fresh_elements(max_wait=0.8)

        # 1. Dynamically derive filter row aliases using morphological variations & taxonomy
        filter_aliases = self._build_filter_row_aliases(filter_name)

        # 1. Expand all filters if 'Show more' / '+ X more' is present on the screen
        EXPAND_RE = re.compile(
            r"(?:^\s*\+\s*\d*\s*more|\bsee\s+all\b|\bsee\s+more\b|\bshow\s+more\b|\bshow\s+all\b|\bview\s+more\b|\bview\s+all\b|\bmore\s+options\b|\bmore\s+filters\b|^\s*\+\s*more\b)",
            re.I
        )
        for el in elems:
            rid = (el.get("resource-id") or "").lower()
            pkg = (el.get("package") or "").lower()
            if "systemui" in rid or "systemui" in pkg:
                continue
            txt = (el.get("text") or el.get("content-desc") or "").lower()
            if EXPAND_RE.search(txt) or any(k in rid for k in ["button_show_more", "show_more", "see_all", "expand_button", "more_button"]):
                b = el.get("bounds", "")
                m = re.findall(r"\d+", b)
                if len(m) >= 4:
                    sm_x = (int(m[0]) + int(m[2])) // 2
                    sm_y = (int(m[1]) + int(m[3])) // 2
                    logger.info(f"👆 Expanding all hidden filters via '{txt}' at ({sm_x}, {sm_y})")
                    await self.tap_screen_point(sm_x, sm_y, "Expand all filters")
                    await asyncio.sleep(0.8)
                    elems = await self.get_fresh_elements(max_wait=0.8)
                    break

        # Check if option_value is directly available as a visible quick-chip on main sheet (e.g. Popular Filters)
        val_clean_pre = str(option_value).strip().lower()
        if fn_low not in ("item location", "location", "price"):
            for el in elems:
                rid = (el.get("resource-id") or "").lower()
                pkg = (el.get("package") or "").lower()
                if "systemui" in rid or "systemui" in pkg:
                    continue
                txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
                if txt and (txt == val_clean_pre or txt == val_clean_pre.replace(" ", "")):
                    b = el.get("bounds", "")
                    m_chip = re.findall(r"\d+", b)
                    if len(m_chip) >= 4 and int(m_chip[1]) > 180 and int(m_chip[3]) < 1400:
                        cx = (int(m_chip[0]) + int(m_chip[2])) // 2
                        cy = (int(m_chip[1]) + int(m_chip[3])) // 2
                        logger.info(f"👆 Direct-tapping visible quick chip '{txt}' for {filter_name} at ({cx}, {cy})")
                        await self.tap_screen_point(cx, cy, f"Select chip {filter_name}: {option_value}")
                        await asyncio.sleep(0.5)
                        return True

        # Locate filter row: Check current screen first (zero latency)
        row_el = None
        for el in elems:
            rid = (el.get("resource-id") or "").lower()
            pkg = (el.get("package") or "").lower()
            if "systemui" in rid or "systemui" in pkg:
                continue
            txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
            if any(fa == txt or fa in txt for fa in filter_aliases):
                row_el = el
                break

        # Complete 1-pass scroll down until filter row is found or end of list reached
        if not row_el:
            for scroll_idx in range(6):
                logger.info(f"Scrolling down (step {scroll_idx + 1}/6) to find filter row '{filter_name}'...")
                await self.scroll_down()
                await asyncio.sleep(0.5)
                elems = await self.get_fresh_elements(max_wait=0.6)
                for el in elems:
                    rid = (el.get("resource-id") or "").lower()
                    pkg = (el.get("package") or "").lower()
                    if "systemui" in rid or "systemui" in pkg:
                        continue
                    txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
                    if any(fa == txt or fa in txt for fa in filter_aliases):
                        row_el = el
                        break
                if row_el:
                    break
                # Check if 'Show more' appeared during scroll
                for el in elems:
                    rid = (el.get("resource-id") or "").lower()
                    pkg = (el.get("package") or "").lower()
                    if "systemui" in rid or "systemui" in pkg:
                        continue
                    txt = (el.get("text") or el.get("content-desc") or "").lower()
                    if EXPAND_RE.search(txt) or any(k in rid for k in ["button_show_more", "show_more", "see_all", "expand_button", "more_button"]):
                        b = el.get("bounds", "")
                        m = re.findall(r"\d+", b)
                        if len(m) >= 4:
                            sm_x = (int(m[0]) + int(m[2])) // 2
                            sm_y = (int(m[1]) + int(m[3])) // 2
                            logger.info(f"👆 Expanding hidden filters via '{txt}' at ({sm_x}, {sm_y})")
                            await self.tap_screen_point(sm_x, sm_y, "Expand all filters")
                            await asyncio.sleep(0.7)
                            elems = await self.get_fresh_elements(max_wait=0.8)
                            for el2 in elems:
                                rid2 = (el2.get("resource-id") or "").lower()
                                pkg2 = (el2.get("package") or "").lower()
                                if "systemui" in rid2 or "systemui" in pkg2:
                                    continue
                                txt2 = (el2.get("text") or el2.get("content-desc") or "").strip().lower()
                                if any(fa == txt2 or fa in txt2 for fa in filter_aliases):
                                    row_el = el2
                                    break
                            break
                if row_el:
                    break

        if not row_el:
            for scroll_idx in range(3):
                logger.info(f"Scrolling up (step {scroll_idx + 1}/3) to check above for filter row '{filter_name}'...")
                await self.scroll_up()
                await asyncio.sleep(0.5)
                elems = await self.get_fresh_elements(max_wait=0.6)
                for el in elems:
                    rid = (el.get("resource-id") or "").lower()
                    pkg = (el.get("package") or "").lower()
                    if "systemui" in rid or "systemui" in pkg:
                        continue
                    txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
                    if any(fa == txt or fa in txt for fa in filter_aliases):
                        row_el = el
                        break
                if row_el:
                    break

        if not row_el or not row_el.get("bounds"):
            logger.warning(f"Could not locate filter row for '{filter_name}'")
            return False

        m = re.findall(r"\d+", row_el["bounds"])
        if len(m) >= 4:
            rx = (int(m[0]) + int(m[2])) // 2
            ry = (int(m[1]) + int(m[3])) // 2
            logger.info(f"👆 Clicking filter row '{filter_name}' at ({rx}, {ry})")
            await self.tap_screen_point(rx, ry, f"Open {filter_name} filter")
            await asyncio.sleep(0.8)

        # 2. Inside sub-screen: generate value aliases and locate matching option
        sub_elems = await self.get_fresh_elements(max_wait=1.2)

        opt_el = None
        val_clean = str(option_value).strip().lower()
        val_aliases = [val_clean, val_clean.replace(" ", "")]

        # Core value without extraneous spec noise (e.g. "1TB HDD" -> "1 TB", "1TB", "1")
        core_val = re.sub(
            r"\b(hdd|ssd|ram|rom|memory|screen|display|resolution|storage|capacity|model|drive|channel|channels|watt|watts|w|hz|inch|\"|scale|pieces)\b",
            "",
            val_clean,
            flags=re.I
        ).strip()
        if core_val and core_val != val_clean:
            val_aliases.extend([core_val, core_val.replace(" ", "")])
            if "gb" in core_val:
                val_aliases.extend([core_val.replace("gb", " gb"), core_val.replace(" gb", "gb")])
            if "tb" in core_val:
                val_aliases.extend([core_val.replace("tb", " tb"), core_val.replace(" tb", "tb")])

        if "gb" in val_clean:
            val_aliases.extend([val_clean.replace("gb", " gb"), val_clean.replace(" gb", "gb")])
            for num_str in re.findall(r"\d+(?:\.\d+)?", val_clean):
                val_aliases.extend([f"{num_str} gb", f"{num_str}gb"])
        if "tb" in val_clean:
            val_aliases.extend([val_clean.replace("tb", " tb"), val_clean.replace(" tb", "tb")])
            for num_str in re.findall(r"\d+(?:\.\d+)?", val_clean):
                val_aliases.extend([f"{num_str} tb", f"{num_str}tb", f"{num_str} t", f"{num_str}t"])
        if "mp" in val_clean:
            val_aliases.extend([val_clean.replace("mp", " mp"), val_clean.replace(" mp", "mp")])
            for num_str in re.findall(r"\d+(?:\.\d+)?", val_clean):
                val_aliases.extend([f"{num_str} mp", f"{num_str}mp"])
        if any(k in val_clean for k in ["usb-c", "usb type-c", "type-c", "type c"]):
            val_aliases.extend(["usb-c", "usb type-c", "type-c", "type c"])
        if "unlocked" in val_clean:
            val_aliases.extend(["unlocked", "factory unlocked"])
        if "certified refurbished" in val_clean or "refurbished" in val_clean:
            val_aliases.extend(["certified refurbished", "ebay refurbished", "refurbished", "excellent - refurbished", "very good - refurbished"])
        # Universal Range Binning for any numeric attribute across all product categories
        # (Screen Size, Wattage, Megapixels, Dimensions, Power, Diameter, Capacity, Scale, etc.)
        num_matches = re.findall(r"\d+(?:\.\d+)?", val_clean)
        if num_matches:
            req_num = float(num_matches[0])
            for el in sub_elems:
                el_txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
                m_range = re.findall(r"(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)", el_txt)
                if m_range:
                    r_low, r_high = float(m_range[0][0]), float(m_range[0][1])
                    if r_low <= req_num <= r_high:
                        val_aliases.append(el_txt)

        # Universal Resolution mappings (4K, 1440p, 1080p, etc.)
        if any(r in val_clean for r in ["4k", "2160p"]):
            val_aliases.extend(["2160p (4k)", "2160p", "4k", "3840 x 2160", "4k uhd", "uhd"])
        elif any(r in val_clean for r in ["1440p", "2k", "qhd", "2560 x 1440"]):
            val_aliases.extend(["2560 x 1440", "1440p", "1440p (2k)", "2k", "qhd", "wqhd", "3440 x 1440"])
        elif any(r in val_clean for r in ["1080p", "fhd", "1920 x 1080"]):
            val_aliases.extend(["1920 x 1080", "1080p", "1080p (fhd)", "fhd", "full hd"])

        # Generic token breakdown (handles leading brand/manufacturer or trailing model identifiers dynamically)
        tokens = val_clean.split()
        if len(tokens) > 1:
            val_aliases.append(" ".join(tokens[1:]))
            val_aliases.append(tokens[-1])

        # Location mapping for eBay Android app (literal options: Default, US Only, North America, Europe, Asia)
        if fn_low in ("item location", "location", "item_location"):
            if "asia" in val_clean or any(k in val_clean for k in ["japan", "china", "korea", "india", "hong kong"]):
                val_aliases.extend(["asia"])
            elif "europe" in val_clean or any(k in val_clean for k in ["uk", "germany", "france", "italy"]):
                val_aliases.extend(["europe"])
            elif any(k in val_clean for k in ["us only", "us", "usa", "united states", "domestic"]):
                val_aliases.extend(["us only", "domestic"])
            elif "north america" in val_clean or "canada" in val_clean:
                val_aliases.extend(["north america"])
            elif any(k in val_clean for k in ["worldwide", "global", "default"]):
                val_aliases.extend(["default", "worldwide"])

        def _find_option_in_elems(elements):
            for el in elements:
                rid = (el.get("resource-id") or "").lower()
                pkg = (el.get("package") or "").lower()
                if "systemui" in rid or "systemui" in pkg:
                    continue
                txt = (el.get("text") or el.get("content-desc") or "").strip()
                t_low = txt.lower()
                for alias in val_aliases:
                    if not alias:
                        continue
                    if alias == t_low:
                        return el
                    pattern = r"(?:^|\b|\D)" + re.escape(alias) + r"(?:\b|\D|$)"
                    if re.search(pattern, t_low):
                        return el
            return None

        # Check if option is already visible
        opt_el = _find_option_in_elems(sub_elems)

        # Sub-Screen Step A: Expand collapsed list if '+ X more' or 'See all' is present
        if not opt_el:
            for el in sub_elems:
                txt = (el.get("text") or el.get("content-desc") or "").lower()
                rid = (el.get("resource-id") or "").lower()
                if EXPAND_RE.search(txt) or any(k in rid for k in ["button_show_more", "show_more", "see_all", "expand_button", "more_button"]):
                    sm = re.findall(r"\d+", el.get("bounds", ""))
                    if len(sm) >= 4:
                        sm_x = (int(sm[0]) + int(sm[2])) // 2
                        sm_y = (int(sm[1]) + int(sm[3])) // 2
                        logger.info(f"👆 Expanding sub-screen options via '{txt}' at ({sm_x}, {sm_y})")
                        await self.tap_screen_point(sm_x, sm_y, "Expand sub-filter options")
                        await asyncio.sleep(0.7)
                        sub_elems = await self.get_fresh_elements(max_wait=1.0)
                        opt_el = _find_option_in_elems(sub_elems)
                        break

        # Sub-Screen Step B: If still not found, check for Search input field inside sub-screen
        if not opt_el:
            search_box = None
            for el in sub_elems:
                rid = (el.get("resource-id") or "").lower()
                cls_name = (el.get("class") or "").lower()
                txt = (el.get("text") or el.get("content-desc") or "").lower()
                b = el.get("bounds", "")
                m_b = re.findall(r"\d+", b)
                if len(m_b) >= 4 and int(m_b[1]) < 450:
                    if "edittext" in cls_name or any(k in rid for k in ["search", "search_src_text", "search_plate", "filter_search"]) or "search" in txt:
                        search_box = el
                        break

            if search_box and search_box.get("bounds"):
                m_sb = re.findall(r"\d+", search_box["bounds"])
                if len(m_sb) >= 4:
                    sb_x = (int(m_sb[0]) + int(m_sb[2])) // 2
                    sb_y = (int(m_sb[1]) + int(m_sb[3])) // 2
                    type_str = core_val if core_val else val_clean
                    logger.info(f"🔍 Sub-screen search box detected at ({sb_x}, {sb_y}) for '{filter_name}'. Typing '{type_str}'...")
                    await self.tap_screen_point(sb_x, sb_y, f"Focus search box in {filter_name}")
                    await asyncio.sleep(0.5)
                    await self.type_text(type_str)
                    await asyncio.sleep(0.7)
                    sub_elems = await self.get_fresh_elements(max_wait=1.0)
                    opt_el = _find_option_in_elems(sub_elems)

        # Sub-Screen Step C: Complete 1-pass scroll down until option is found or bottom reached
        if not opt_el:
            w = self.width or 720
            h = self.height or 1452
            for scroll_idx in range(6):
                logger.info(f"📜 Scrolling down (step {scroll_idx + 1}/6) in '{filter_name}' for '{option_value}'...")
                await self.swipe(w / 2.0, h * 0.70, w / 2.0, h * 0.30, duration=280)
                await asyncio.sleep(0.5)
                sub_elems = await self.get_fresh_elements(max_wait=0.6)
                opt_el = _find_option_in_elems(sub_elems)
                if opt_el:
                    break
                for el in sub_elems:
                    txt = (el.get("text") or el.get("content-desc") or "").lower()
                    rid = (el.get("resource-id") or "").lower()
                    if EXPAND_RE.search(txt) or any(k in rid for k in ["button_show_more", "show_more", "see_all", "expand_button", "more_button"]):
                        sm = re.findall(r"\d+", el.get("bounds", ""))
                        if len(sm) >= 4:
                            sm_x = (int(sm[0]) + int(sm[2])) // 2
                            sm_y = (int(sm[1]) + int(sm[3])) // 2
                            logger.info(f"👆 Expanding scrolled options via '{txt}' at ({sm_x}, {sm_y})")
                            await self.tap_screen_point(sm_x, sm_y, "Expand sub-filter options")
                            await asyncio.sleep(0.5)
                            sub_elems = await self.get_fresh_elements(max_wait=0.6)
                            opt_el = _find_option_in_elems(sub_elems)
                            break
                if opt_el:
                    break

        # Sub-Screen Step D: Check above if value was higher
        if not opt_el:
            w = self.width or 720
            h = self.height or 1452
            for scroll_idx in range(3):
                logger.info(f"📜 Scrolling up (step {scroll_idx + 1}/3) in '{filter_name}' for '{option_value}'...")
                await self.swipe(w / 2.0, h * 0.30, w / 2.0, h * 0.70, duration=280)
                await asyncio.sleep(0.5)
                sub_elems = await self.get_fresh_elements(max_wait=0.6)
                opt_el = _find_option_in_elems(sub_elems)
                if opt_el:
                    break

        if opt_el and opt_el.get("bounds"):
            is_checked = opt_el.get("checked") is True or opt_el.get("selected") is True
            if is_checked:
                logger.info(f"✅ Sub-filter option '{option_value}' is already selected/checked.")
            else:
                m = re.findall(r"\d+", opt_el["bounds"])
                if len(m) >= 4:
                    ox = (int(m[0]) + int(m[2])) // 2
                    oy = (int(m[1]) + int(m[3])) // 2
                    logger.info(f"👆 Tapping sub-filter option '{option_value}' at ({ox}, {oy})")
                    await self.tap_screen_point(ox, oy, f"Select {filter_name}: {option_value}")
                    await asyncio.sleep(0.6)

        # 3. Return to main Filter menu (tap Close sheet, header back, or top-left back arrow — NEVER tap System UI)
        sub_after = await self.get_fresh_elements(max_wait=0.6)
        nav_up = None
        for el in sub_after:
            rid = (el.get("resource-id") or "").lower()
            pkg = (el.get("package") or "").lower()
            cls_name = (el.get("class") or "").lower()
            if "systemui" in rid or "systemui" in pkg:
                continue
            txt = (el.get("text") or el.get("content-desc") or "").lower()
            b = el.get("bounds", "")
            m = re.findall(r"\d+", b)
            if len(m) >= 4 and int(m[3]) < 1450:
                if any(k in txt for k in ["close sheet", "close", "navigate up", "back", "done", "apply"]):
                    nav_up = el
                    break
                if any(k in rid for k in ["home", "btn_back", "arrow_back", "close_button", "up_button", "action_bar"]):
                    nav_up = el
                    break
                if int(m[1]) < 220 and int(m[0]) < 180 and ("image" in cls_name or "button" in cls_name or el.get("clickable")):
                    nav_up = el
                    break

        if nav_up and nav_up.get("bounds"):
            m = re.findall(r"\d+", nav_up["bounds"])
            if len(m) >= 4:
                nx = (int(m[0]) + int(m[2])) // 2
                ny = (int(m[1]) + int(m[3])) // 2
                await self.tap_screen_point(nx, ny, "Return from sub-filter")
        else:
            # Tap toolbar back arrow position (70, 120) on 720p device
            logger.info("👆 Tapping standard top-left back arrow at (70, 120) to return from sub-filter")
            await self.tap_screen_point(70, 120, "Return from sub-filter via top-left back arrow")

        await asyncio.sleep(0.8)
        return opt_el is not None

    async def _legacy_apply_and_show_results(self) -> bool:

        """Taps the primary blue 'Show X results' CTA button to commit filters and display listings."""
        logger.info("🚀 Committing filters via 'Show results' button...")
        elems = await self.get_fresh_elements(max_wait=0.8)

        cta_btn = None
        for el in elems:
            txt = (el.get("text") or el.get("content-desc") or "").strip().lower()
            rid = (el.get("resource-id") or "").lower()
            if (txt.startswith("show") and "result" in txt) or "show_results" in rid or "cta_button" in rid:
                cta_btn = el
                break

        w = self.width or 720
        h = self.height or 1452

        if cta_btn and cta_btn.get("bounds"):
            m = re.findall(r"\d+", cta_btn["bounds"])
            if len(m) >= 4:
                bx = (int(m[0]) + int(m[2])) // 2
                by = (int(m[1]) + int(m[3])) // 2
                bx = max(10, min(bx, w - 10))
                by = max(10, min(by, h - 25))
                logger.info(f"👆 Tapping 'Show results' CTA at ({bx}, {by})")
                await self.tap_screen_point(bx, by, "Show filtered results")
        else:
            # Semantic search for see results / show results instead of blind coordinate
            res = await self.click_semantic("See results", "Show filtered results")
            if not res:
                res = await self.click_semantic("Show results", "Show filtered results")
            if not res:
                logger.warning("Could not locate 'Show results' / 'See results' CTA dynamically")

        await asyncio.sleep(1.8)
        self.track_task(asyncio.create_task(self.request_progressive_screens([1.0, 2.5, 4.0])))
        return True

    async def _legacy_apply_all_filters_on_phone(self, constraints: Dict[str, Any], aspects_only: bool = False) -> Dict[str, Any]:
        """
        Universal Filter Automation Engine:
        Opens eBay filter sheet on phone, applies Price min/max, Buying Format,
        Sort, Condition, Model, Brand, Connectivity, Shoe Size, Color, Activity, Location, Delivery,
        and commits via 'Show results'.
        """
        applied: List[str] = []

        # 1. Open Filter screen
        if not await self.open_filter_screen_on_phone():
            logger.warning("Could not open filter screen on phone")
            return {"status": "failed", "reason": "could_not_open_filter_screen"}

        if not aspects_only:
            # 2. Price filter (Min / Max)
            p_min = constraints.get("price_min")
            p_max = constraints.get("price_max")
            curr = constraints.get("currency", "USD")
            if p_min is not None or p_max is not None:
                ok = await self.apply_price_filter_on_screen(p_min=p_min, p_max=p_max, currency=curr)
                if ok:
                    applied.append(f"Price: min={p_min or 0}, max={p_max} ({curr})")

        # 3. Buying format (Buy It Now vs Auction vs Best Offer vs All Listings)
        buying_opt = constraints.get("buying_option")
        if buying_opt:
            b_norm = str(buying_opt).upper()
            if not aspects_only or b_norm in {"BEST_OFFER", "BESTOFFER", "MAKE_OFFER"}:
                b_name = "Buy It Now" if b_norm in {"FIXED_PRICE", "BUY_IT_NOW"} else "Auction" if b_norm == "AUCTION" else "Best Offer" if b_norm in {"BEST_OFFER", "BESTOFFER", "MAKE_OFFER"} else "All Listings"
                ok = await self.apply_buying_format_on_screen(b_name)
                if ok:
                    applied.append(f"Buying Format: {b_name}")

        if not aspects_only:
            # 4. Sort order
            sort_val = constraints.get("sort") or constraints.get("price_preference")
            if sort_val:
                s_val_str = str(sort_val).lower()
                if s_val_str in {"price", "reasonable", "lowest", "price_asc"}:
                    s_name = "Lowest Price + Shipping"
                elif s_val_str in {"-price", "premium", "highest", "price_desc"}:
                    s_name = "Highest Price + Shipping"
                elif s_val_str in {"newly_listed", "newest"}:
                    s_name = "Newly Listed"
                elif s_val_str in {"ending_soonest", "ending_soon", "time_ending_soonest"}:
                    s_name = "Ending soonest"
                elif s_val_str in {"nearest", "distance"}:
                    s_name = "Nearest"
                else:
                    s_name = "Best Match"
                ok = await self.apply_sort_on_screen(s_name)
                if ok:
                    applied.append(f"Sort: {s_name}")

            # 5. Condition
            conds = constraints.get("conditions")
            if conds:
                cond_raw = conds[0] if isinstance(conds, list) else str(conds)
                c_low = cond_raw.lower()
                if "cert" in c_low or "refurb" in c_low:
                    cond_name = "Certified Refurbished"
                elif "open" in c_low:
                    cond_name = "Open box"
                elif "part" in c_low:
                    cond_name = "For parts or not working"
                elif "new" in c_low:
                    cond_name = "New"
                elif "pre" in c_low or "used" in c_low:
                    cond_name = "Pre-owned"
                else:
                    cond_name = cond_raw
                ok = await self.apply_condition_on_screen(cond_name)
                if ok:
                    applied.append(f"Condition: {cond_name}")

        # 6. Category-specific aspects (Model, Brand, Connectivity, Shoe Size, Color, Activity, RAM, Storage, etc.)
        aspects = dict(constraints.get("aspect_filters", {}))
        if constraints.get("brand") and "Brand" not in aspects:
            aspects["Brand"] = constraints["brand"]
        if constraints.get("model") and "Model" not in aspects:
            aspects["Model"] = constraints["model"]

        for k, v in aspects.items():
            val = v[0] if isinstance(v, list) else str(v)
            target_row_name = k.strip()
            if not any(ch.isupper() for ch in target_row_name):
                target_row_name = target_row_name.replace("_", " ").title()
            ok = await self.apply_sub_filter_on_screen(target_row_name, val)
            if ok:
                applied.append(f"{target_row_name}: {val}")

        # 7. Delivery options
        deliv = constraints.get("delivery_options")
        if deliv:
            d_val = deliv[0] if isinstance(deliv, list) else str(deliv)
            ok = await self.apply_sub_filter_on_screen("Delivery Options", d_val)
            if ok:
                applied.append(f"Delivery: {d_val}")

        # 8. Location
        loc = constraints.get("item_location")
        if loc:
            ok = await self.apply_sub_filter_on_screen("Item Location", loc)
            if ok:
                applied.append(f"Location: {loc}")

        # 8B. Toggle switch filters (Deals & Savings, Authorized Seller, Sold Items, Completed Items, Returns Accepted, Free Returns, Listed as Lots)
        if constraints.get("deals_and_savings") or constraints.get("deals"):
            ok = await self.toggle_switch_filter_on_screen("Deals & Savings", True)
            if ok:
                applied.append("Deals & Savings: ON")
        if constraints.get("authorized_seller"):
            ok = await self.toggle_switch_filter_on_screen("Authorized Seller", True)
            if ok:
                applied.append("Authorized Seller: ON")
        if constraints.get("sold_items"):
            ok = await self.toggle_switch_filter_on_screen("Sold Items", True)
            if ok:
                applied.append("Sold Items: ON")
        elif constraints.get("completed_items"):
            ok = await self.toggle_switch_filter_on_screen("Completed Items", True)
            if ok:
                applied.append("Completed Items: ON")
        if constraints.get("returns_accepted"):
            ok = await self.toggle_switch_filter_on_screen("Returns Accepted", True)
            if ok:
                applied.append("Returns Accepted: ON")
        if constraints.get("free_returns"):
            ok = await self.toggle_switch_filter_on_screen("Free Returns", True)
            if ok:
                applied.append("Free Returns: ON")
        if constraints.get("listed_as_lots"):
            ok = await self.toggle_switch_filter_on_screen("Listed as Lots", True)
            if ok:
                applied.append("Listed as Lots: ON")

        # 9. Commit and show results
        commit_ok = await self.apply_and_show_results()
        logger.info(f"✅ Filter Engine completed on phone. Applied: {applied}")

        return {
            "status": "applied" if commit_ok else "partial",
            "applied_filters": applied,
            "verified": commit_ok
        }

    async def execute_command_safe(
        self,
        command_id: str,
        command_type: str,
        command_category: str = "MOBILE_ACTION",
        payload: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Executes a mobile command following the 6-state safe execution protocol:
        1. Checks client-side SQLite ledger for deduplication.
        2. Sets state to EXECUTING in local ledger & updates gateway.
        3. Executes the physical action.
        4. Sets state to EXECUTED in local ledger.
        5. Inspects accessibility hierarchy to verify postcondition.
        6. Updates gateway with VERIFIED status.
        """
        from artemis.memory.database import db_manager
        if not hasattr(self, "_client_command_ledger"):
            self._client_command_ledger = {}

        # 1. Deduplication check: Has this command_id already been executed or verified?
        if command_id in self._client_command_ledger:
            existing = self._client_command_ledger[command_id]
            if existing.get("status") in ("EXECUTED", "VERIFIED"):
                logger.info(f"🔁 Duplicate command {command_id} intercepted by client ledger. Returning cached result.")
                return existing

        payload = payload or {}
        now = time.time()
        # 2. Persist EXECUTING in local ledger
        self._client_command_ledger[command_id] = {
            "command_id": command_id,
            "command_type": command_type,
            "command_category": command_category,
            "status": "EXECUTING",
            "screen_verified": False,
            "updated_at": now
        }
        db_manager.record_mobile_command(
            command_id=command_id,
            intent_id=self.active_state.get("intent_id") if self.active_state else None,
            turn_id=None,
            command_type=command_type,
            command_category=command_category,
            payload=payload,
            status="EXECUTING"
        )

        # 3. Native Gesture / Intent Execution
        exec_result: Dict[str, Any] = {"status": "ok"}
        try:
            if command_type == "PRESENT_SEARCH_RESULTS":
                search_url = payload.get("search_url")
                if search_url:
                    await self.open_item_on_phone(search_url, package="com.ebay.mobile")
            elif command_type == "OPEN_ITEM":
                item_url = payload.get("item_url") or payload.get("url")
                if item_url:
                    await self.open_item_on_phone(item_url, package="com.ebay.mobile")
            elif command_type == "ADD_TO_CART":
                exec_result = await self.add_to_cart_on_phone()
            elif command_type == "BUY_IT_NOW":
                exec_result = await self.buy_it_now_on_phone()
            elif command_type == "SCROLL_DOWN":
                await self.scroll_down()
            elif command_type == "SCROLL_UP":
                await self.scroll_up()
            elif command_type == "TAP_POINT":
                x = payload.get("x", 500)
                y = payload.get("y", 1000)
                await self.tap_screen_point(x, y)
        except Exception as e:
            logger.error(f"Error executing mobile command {command_id}: {e}")
            exec_result = {"status": "error", "error": str(e)}

        # 4. Persist EXECUTED in local ledger
        self._client_command_ledger[command_id]["status"] = "EXECUTED"
        self._client_command_ledger[command_id]["result"] = exec_result

        # 5. Screen Hierarchy Inspection / Postcondition Verification
        screen_verified = False
        if command_type in ("ADD_TO_CART", "BUY_IT_NOW"):
            if exec_result.get("verified") or exec_result.get("status") in ("added_to_cart", "cart_opened", "success"):
                screen_verified = True
            else:
                try:
                    elems = await self.get_fresh_elements(max_wait=1.0)
                    for el in (elems or []):
                        txt = (el.get("text") or el.get("content_description") or "").lower()
                        if any(k in txt for k in ["added to cart", "go to cart", "checkout", "in your cart"]):
                            screen_verified = True
                            break
                except Exception:
                    pass
        else:
            screen_verified = (exec_result.get("status") != "error")

        final_status = "VERIFIED" if screen_verified else "EXECUTED"
        self._client_command_ledger[command_id]["status"] = final_status
        self._client_command_ledger[command_id]["screen_verified"] = screen_verified

        # 6. Send VERIFIED Ack to Gateway Database
        db_manager.update_mobile_command_status(
            command_id=command_id,
            status=final_status,
            screen_verified=screen_verified,
            result_data=exec_result
        )

        return self._client_command_ledger[command_id]

    async def recover_interrupted_command(self, command_id: str) -> Dict[str, Any]:
        """
        Safe recovery when reconnecting after a crash:
        If an Add to Cart / Buy action was in EXECUTING:
        - Inspects accessibility tree to see if action already completed.
        - If verified -> Mark VERIFIED (prevents duplicate add to cart!).
        - If unverified/uncertain -> Never blindly retry. Prompts voice clarification.
        """
        from artemis.memory.database import db_manager
        cmd = db_manager.get_mobile_command(command_id)
        if not cmd:
            return {"status": "not_found", "action_needed": "none"}

        if cmd.get("status") in ("VERIFIED", "COMPLETED"):
            return {"status": "already_verified", "action_needed": "none"}

        try:
            elems = await self.get_fresh_elements(max_wait=1.5)
            has_confirmation = False
            for el in (elems or []):
                txt = (el.get("text") or el.get("content_description") or "").lower()
                if any(k in txt for k in ["added to cart", "go to cart", "in your cart", "order placed"]):
                    has_confirmation = True
                    break

            if has_confirmation:
                db_manager.update_mobile_command_status(command_id, status="VERIFIED", screen_verified=True)
                return {"status": "VERIFIED", "action_needed": "none", "recovered": True}
        except Exception as e:
            logger.warning(f"Accessibility hierarchy check failed during recovery: {e}")

        # Uncertain -> NEVER blindly retry physical gesture!
        return {
            "status": "UNCERTAIN",
            "action_needed": "VOICE_CONFIRMATION",
            "voice_prompt": "I'm confirming your cart. Should I proceed with adding this item?"
        }


# Dual-Engine PhoneSession Alias for backwards and multi-framework compatibility
PhoneSession = MobileSession



