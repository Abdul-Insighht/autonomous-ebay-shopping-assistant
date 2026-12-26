import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from artemis.core.config import settings
from artemis.core.logger import get_logger
from artemis.gateway.dashboard import DASHBOARD_HTML
from artemis.gateway.session import MobileSession
from artemis.gateway.pipeline import (
    execute_full_pipeline,
    broadcast_to_dashboards,
    broadcast_screen,
    log_event,
    log_buffer,
    active_dashboards,
    registered_dashboards,
)
from backend.identity.buyer_principal import (
    verify_buyer_session,
    BuyerPrincipal,
    require_same_owner,
)
from backend.actions.production_policy_gatekeeper import (
    check_dispatch,
    ActionClass,
    DistributionChannel,
)

logger = get_logger("gateway_server")
GATEWAY_STARTED_AT = datetime.now(timezone.utc).isoformat()

from contextlib import asynccontextmanager

@asynccontextmanager
async def _gateway_lifespan(_app: FastAPI):
    from backend.ai.llm_gateway import llm_gateway
    llm_gateway.get_http_client()
    try:
        yield
    finally:
        await llm_gateway.close_http_client()

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="High-performance backend for Autonomous eBay Shopping Assistant & Android Floating Orb",
    lifespan=_gateway_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Active connected physical phone sessions (device_id -> MobileSession)
active_sessions: Dict[str, MobileSession] = {}


def _authorized(token):
    expected = settings.GATEWAY_AUTH_TOKEN
    return bool(expected and token and hmac.compare_digest(str(token), str(expected)))


PUBLIC_API_PATHS = {"/api/health", "/api/auth/dev-login"}

@app.middleware("http")
async def protect_api(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.url.path not in PUBLIC_API_PATHS:
        has_gateway_token = _authorized(request.headers.get("x-auth-token")) or _authorized(request.headers.get("authorization", "").replace("Bearer ", ""))
        has_buyer_token = False
        bearer = request.headers.get("authorization", "")
        if bearer.lower().startswith("bearer "):
            try:
                verify_buyer_session(bearer[7:].strip())
                has_buyer_token = True
            except Exception:
                pass
        elif "buyer_session" in request.cookies:
            try:
                verify_buyer_session(request.cookies.get("buyer_session"))
                has_buyer_token = True
            except Exception:
                pass
        if not (has_gateway_token or has_buyer_token):
            return JSONResponse(status_code=401, content={"error": "Gateway authentication required"})

    if (request.method == "POST" and request.url.path.startswith("/api/device/") and
            request.url.path not in {"/api/device/observe", "/api/device/request_screen"}):
        return JSONResponse(status_code=503, content={"error": "Direct device mutation is unavailable until durable authorization and verification are integrated"})
    return await call_next(request)


async def require_buyer(request: Request) -> BuyerPrincipal:
    """Verifies the human buyer principal via cryptographic Bearer token or HttpOnly buyer_session cookie.
    Never treats a shared GATEWAY_AUTH_TOKEN as a human buyer identity.
    """
    candidates: List[str] = []
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        candidates.append(auth_header[7:].strip())
    if request.headers.get("x-buyer-session"):
        candidates.append(request.headers["x-buyer-session"].strip())
    if "buyer_session" in request.cookies and request.cookies.get("buyer_session"):
        candidates.append(str(request.cookies.get("buyer_session")).strip())

    for tok in candidates:
        if not tok:
            continue
        try:
            return verify_buyer_session(tok)
        except PermissionError:
            continue

    raise HTTPException(status_code=401, detail="BUYER_LOGIN_REQUIRED")

class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    query: str = Field(min_length=1, max_length=2000)
    price_max: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    category_id: Optional[str] = Field(default=None, pattern=r"^\d+$")
    image_base64: Optional[str] = None
    marketplace_id: Optional[str] = "EBAY_US"
    device_id: Optional[str] = None
    session_id: Optional[str] = None
    conversation_id: Optional[str] = None
    user_id: Optional[str] = None

class ImageSearchRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    image: str = Field(min_length=10, description="Base64 encoded image or data URI")
    query: Optional[str] = None
    category_id: Optional[str] = Field(default=None, pattern=r"^\d+$")
    price_max: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    marketplace_id: Optional[str] = "EBAY_US"
    device_id: Optional[str] = None
    session_id: Optional[str] = None
    conversation_id: Optional[str] = None
    user_id: Optional[str] = None

class BagAddItemRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    user_id: str
    item: Dict[str, Any]
    quantity: int = 1
    variation_aspects: Optional[Dict[str, str]] = None
    session_id: Optional[str] = None
    task_id: Optional[str] = None

class BagUpdateItemRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    user_id: str
    line_id: str
    quantity: int

class BagRemoveItemRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    user_id: str
    line_id: str

class BagClearRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    user_id: str

class ActionPrepareRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    action_type: str
    user_id: str
    item: Optional[Dict[str, Any]] = None
    quantity: int = 1
    proposed_amount: Optional[float] = None
    buyer_message: Optional[str] = None
    session_id: Optional[str] = None
    task_id: Optional[str] = None

class ActionConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    action_id: str
    nonce: str
    user_id: str
    expected_version: int = Field(..., ge=0, strict=True, description="Enforced authoritative state version for CAS optimistic concurrency (strict non-negative int)")
    user_oauth_token: Optional[str] = None
    has_specialized_api_approval: bool = False

class ActionHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    item: Dict[str, Any]
    action_intent: Optional[str] = "OPEN_ITEM"

class JourneyInitiateRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    user_id: str
    item: Dict[str, Any]
    quantity: int = 1
    selected_variation_aspects: Optional[Dict[str, str]] = None
    session_id: Optional[str] = None
    device_id: Optional[str] = None
    vehicle_context: Optional[Dict[str, str]] = None

class JourneyOutcomeRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    user_id: str
    outcome_state: str
    evidence: Optional[Dict[str, Any]] = None

class OpenItemRequest(BaseModel):
    url: str
    title: Optional[str] = "Item"

class SpeakRequest(BaseModel):
    text: str

@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/dashboard")

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    # Never leak GATEWAY_AUTH_TOKEN or auto-mint a shared generic "dashboard_buyer" session.
    rendered = DASHBOARD_HTML.replace("__GATEWAY_TOKEN__", "")
    return HTMLResponse(
        content=rendered,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )

@app.get("/api/health")
async def health_check():
    return {
        "status": "online",
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "runtime": {"pid": os.getpid(), "started_at": GATEWAY_STARTED_AT,
                    "filter_engine": "popular-filters-readiness-v6"},
        "ebay_configured": settings.has_ebay_credentials,
        "ebay_environment": settings.EBAY_ENVIRONMENT,
        "active_phone_sessions": len(active_sessions),
        "active_dashboards": len(active_dashboards),
    }

def get_primary_host_ip() -> str:
    """Dynamically resolves primary LAN IP address."""
    import socket
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.1)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass
    ip_list = sorted(list(ips))
    return ip_list[0] if ip_list else "localhost"

@app.get("/api/connection_info")
async def connection_info():
    """Dynamically resolves host IP addresses and returns connection commands for mobile pairing."""
    primary_ip = get_primary_host_ip()
    return {
        "host_ips": [primary_ip],
        "primary_ip": primary_ip,
        "port": settings.PORT,
        "wifi_ws_url": f"ws://{primary_ip}:{settings.PORT}/ws",
        "usb_adb_ws_url": f"ws://127.0.0.1:{settings.PORT}/ws",
        "adb_reverse_cmd": f"adb reverse tcp:{settings.PORT} tcp:{settings.PORT}",
        "active_phones_count": len(active_sessions),
    }

@app.get("/api/active_candidates")
async def api_active_candidates(session_id: Optional[str] = None, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Returns active verified candidate listings strictly for the authenticated buyer's own session."""
    from artemis.gateway.pipeline import get_last_active_state
    if session_id and session_id != buyer.session_id:
        candidate_state = get_last_active_state(session_id=session_id)
        owner = candidate_state.get("user_id")
        if owner and str(owner) != buyer.user_id:
            raise HTTPException(status_code=403, detail="SESSION_OWNER_MISMATCH")
        if not owner:
            raise HTTPException(status_code=403, detail="SESSION_OWNER_MISMATCH")
    target_sess = session_id or buyer.session_id
    state = get_last_active_state(session_id=target_sess)
    return {
        "items": state.get("items", []),
        "search_query": state.get("search_query", ""),
        "price_preference": state.get("price_preference"),
        "count": len(state.get("items", [])),
    }



@app.get("/download-apk")
@app.get("/apk")
async def download_apk():
    root_path = Path(__file__).resolve().parent.parent.parent
    for cand in [
        root_path / "packages" / "artemis-accessibility-helper" / "ArtemisAccessibilityHelper.apk",
        root_path / "AutoMobiusHelper.apk",
        root_path / "packages" / "artemis-accessibility-helper" / "AutoMobiusHelper.apk",
    ]:
        if cand.exists():
            return FileResponse(
                str(cand),
                media_type="application/vnd.android.package-archive",
                filename="ArtemisAccessibilityHelper.apk",
            )
    return JSONResponse(status_code=404, content={"error": "AutoMobiusHelper.apk not found"})

async def _execute_authenticated_search(
    req: SearchRequest,
    request: Request,
    response: Response,
    buyer: BuyerPrincipal,
):
    """
    Shared internal search execution that strictly enforces verified BuyerPrincipal,
    fail-closed session/conversation ownership, and per-buyer device dispatch.
    """
    claimed_uid = req.user_id or request.headers.get("x-user-id") or request.query_params.get("user_id")
    if claimed_uid and str(claimed_uid) != buyer.user_id:
        return JSONResponse(
            status_code=403,
            content={"error": "Cannot access or dispatch search for another buyer's user_id"},
        )

    req_user_id = buyer.user_id
    req_conv_id = req.conversation_id or request.headers.get("x-conversation-id") or request.query_params.get("conversation_id")

    # Fail-closed session ownership verification
    if req.session_id and req.session_id != buyer.session_id:
        from artemis.gateway.pipeline import get_last_active_state
        existing_st = get_last_active_state(session_id=req.session_id)
        owner = existing_st.get("user_id") if isinstance(existing_st, dict) else None
        if not owner or str(owner) != buyer.user_id:
            return JSONResponse(status_code=403, content={"error": "Session is unknown or belongs to another buyer"})

    # Fail-closed conversation ownership verification (rejects nonexistent, ownerless, and foreign conversations)
    if req_conv_id:
        from backend.memory.store import get_store
        _store = get_store()
        conv_rec = _store.get_conversation(req_conv_id)
        if not conv_rec:
            return JSONResponse(status_code=403, content={"error": "Conversation does not exist or is inaccessible"})
        conv_owner = str(conv_rec.get("user_id") or "").strip()
        if not conv_owner:
            return JSONResponse(status_code=403, content={"error": "Conversation has no valid owner"})
        if conv_owner != buyer.user_id:
            owner_user = _store.get_user(conv_owner)
            ext_owner = str(owner_user.get("external_user_id") or "").strip() if isinstance(owner_user, dict) else ""
            if ext_owner != buyer.user_id:
                return JSONResponse(status_code=403, content={"error": "Conversation belongs to another buyer"})

    # Restrict device dispatch strictly to devices owned by this verified buyer
    selected = {
        key: sess for key, sess in active_sessions.items()
        if getattr(sess, "connected", True)
        and (getattr(sess, "authenticated_user_id", None) or getattr(sess, "user_id", None)) == req_user_id
    }
    if req.device_id:
        selected = {key: sess for key, sess in selected.items() if sess.device_id == req.device_id}
        if not selected:
            return JSONResponse(status_code=404, content={"error": f"Selected phone '{req.device_id}' is not connected for this buyer"})

    # Immediate visual feedback: switch ONLY this buyer's connected phone orb to yellow (thinking)
    for s in selected.values():
        try:
            await s.send_json({
                "type": "task_status",
                "status": "thinking",
                "message": f"Searching eBay for '{req.query}'..."
            })
        except Exception:
            pass
    scope = req.session_id or buyer.session_id or request.cookies.get("shopping_session")
    if not scope or len(scope) < 8:
        scope = uuid.uuid4().hex
        response.set_cookie("shopping_session", scope, httponly=True, samesite="strict", secure=request.url.scheme == "https")
    result = await execute_full_pipeline(
        query=req.query,
        price_max=req.price_max,
        category_id=req.category_id,
        source="web",
        active_sessions=selected,
        session_id=scope,
        user_id=req_user_id,
        conversation_id=req_conv_id,
    )
    return result


@app.post("/api/search")
async def api_search(
    req: SearchRequest,
    request: Request,
    response: Response,
    buyer: BuyerPrincipal = Depends(require_buyer),
):
    """
    Executes search strictly under the authenticated BuyerPrincipal and dispatches
    ONLY to that buyer's own mobile device (never to other users' connected phones).
    """
    return await _execute_authenticated_search(req, request, response, buyer)

@app.post("/api/search_by_image")
async def api_search_by_image(
    req: ImageSearchRequest,
    request: Request,
    response: Response,
    buyer: BuyerPrincipal = Depends(require_buyer),
):
    """
    Ingress point for user-driven visual product search via official eBay Browse search_by_image.
    Restricted to official supported marketplaces: EBAY_US, EBAY_DE, EBAY_GB, EBAY_AU.
    """
    from backend.ebay.browse_client import BrowseClient
    from artemis.ebay.validator import ItemValidator
    from artemis.ai.conversational_advisor import ConversationalAdvisor

    SUPPORTED_IMAGE_MARKETPLACES = {"EBAY_US", "EBAY_DE", "EBAY_GB", "EBAY_AU"}
    mkt = str(req.marketplace_id or "EBAY_US").upper()
    if mkt not in SUPPORTED_IMAGE_MARKETPLACES:
        return JSONResponse(
            status_code=400,
            content={
                "error": f"Image search is not supported in marketplace '{mkt}'. Supported marketplaces are EBAY_US, EBAY_DE, EBAY_GB, EBAY_AU.",
                "capability_status": "UNSUPPORTED_MARKETPLACE"
            }
        )

    try:
        clean_b64 = BrowseClient.normalize_image_payload(req.image)
    except ValueError as ve:
        return JSONResponse(status_code=400, content={"error": f"Invalid image payload: {ve}"})

    params: Dict[str, str] = {}
    if req.category_id:
        params["category_ids"] = str(req.category_id)
    if req.price_max is not None:
        from backend.ebay.catalog_intelligence import marketplace_currency
        params["filter"] = f"price:[..{float(req.price_max)}],priceCurrency:{marketplace_currency(mkt)}"

    log_event("IMAGE_INGRESS", f"Processing visual search (payload length: {len(clean_b64)} chars) on {mkt}...")

    try:
        from backend.ebay.transport import BrowseContext
        ctx = BrowseContext.configured({"marketplace": mkt})
        search_res = await BrowseClient.search_by_image(clean_b64, params=params, context=ctx)
    except Exception as exc:
        logger.warning(f"Browse search_by_image failed: {exc}")
        if req.query:
            log_event("IMAGE_INGRESS", f"Visual search failed; falling back to textual query '{req.query}'", owner_user_id=buyer.user_id)
            return await _execute_authenticated_search(
                SearchRequest(
                    query=req.query,
                    price_max=req.price_max,
                    category_id=req.category_id,
                    marketplace_id=mkt,
                    session_id=getattr(req, "session_id", None),
                    conversation_id=getattr(req, "conversation_id", None),
                    user_id=buyer.user_id,
                ),
                request,
                response,
                buyer,
            )
        return JSONResponse(status_code=502, content={"error": "eBay visual search unavailable", "details": str(exc)})

    items = search_res.get("items") or search_res.get("itemSummaries") or []
    constraints = {
        "search_query": req.query or "Visual Image Search",
        "price_max": req.price_max,
        "category_id": req.category_id,
        "marketplace_id": mkt,
    }

    # Validate candidates using evidence-based ItemValidator
    audit_res = ItemValidator.audit_and_classify(items, constraints)
    verified = audit_res["verified"]
    unconfirmed = audit_res["unconfirmed"]
    # Never leak unverified listings into verified candidates
    candidates = verified

    speech = (
        f"I found {len(candidates)} listings verified as matching your criteria on eBay."
        if candidates
        else "No verified matching listings found for this image."
    )

    out = {
        "action": "image_search_results",
        "query": req.query or "Visual Image Search",
        "items": candidates,
        "verified_count": len(verified),
        "unconfirmed_count": len(unconfirmed),
        "total": search_res.get("total", len(candidates)),
        "speech_response": speech,
        "marketplace_id": mkt,
        "refinements": search_res.get("refinements", {}),
    }
    await broadcast_to_dashboards({"type": "image_search_result", "data": out}, owner_user_id=buyer.user_id)
    return out

# -----------------------------------------------------------------------------
# Phase 6: Internal Shopping Bag & Autonomous Action Orchestrator Endpoints
# -----------------------------------------------------------------------------

@app.get("/api/bag")
async def api_get_bag(user_id: Optional[str] = None, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Retrieve user's internal shopping bag lines and multi-currency subtotals."""
    target_user = user_id or buyer.user_id
    if target_user != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.shopping_bag import bag_manager
    bag = bag_manager.get_bag(buyer.user_id)
    return bag

@app.post("/api/bag/add")
async def api_add_to_bag(req: BagAddItemRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Add an item/variation to user's persistent internal shopping bag."""
    if req.user_id != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.shopping_bag import bag_manager
    try:
        updated_bag = bag_manager.add_item(
            user_id=buyer.user_id,
            item=req.item,
            quantity=req.quantity,
            variation_aspects=req.variation_aspects,
            session_id=req.session_id or buyer.session_id,
            task_id=req.task_id,
        )
        await broadcast_to_dashboards({"type": "bag_updated", "user_id": buyer.user_id, "data": updated_bag}, owner_user_id=buyer.user_id)
        return {"status": "SUCCEEDED", "bag": updated_bag}
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.post("/api/bag/update")
async def api_update_bag_quantity(req: BagUpdateItemRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Update quantity of an internal bag line. If quantity <= 0, line is removed."""
    if req.user_id != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.shopping_bag import bag_manager
    try:
        updated_bag = bag_manager.update_quantity(buyer.user_id, req.line_id, req.quantity)
        await broadcast_to_dashboards({"type": "bag_updated", "user_id": buyer.user_id, "data": updated_bag}, owner_user_id=buyer.user_id)
        return {"status": "SUCCEEDED", "bag": updated_bag}
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.post("/api/bag/remove")
async def api_remove_from_bag(req: BagRemoveItemRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Remove a line from user's internal shopping bag."""
    if req.user_id != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.shopping_bag import bag_manager
    try:
        updated_bag = bag_manager.remove_item(buyer.user_id, req.line_id)
        await broadcast_to_dashboards({"type": "bag_updated", "user_id": buyer.user_id, "data": updated_bag}, owner_user_id=buyer.user_id)
        return {"status": "SUCCEEDED", "bag": updated_bag}
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.post("/api/bag/clear")
async def api_clear_bag(req: BagClearRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Empty user's internal shopping bag."""
    if req.user_id != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.shopping_bag import bag_manager
    try:
        cleared_bag = bag_manager.clear_bag(buyer.user_id)
        await broadcast_to_dashboards({"type": "bag_updated", "user_id": buyer.user_id, "data": cleared_bag}, owner_user_id=buyer.user_id)
        return {"status": "SUCCEEDED", "bag": cleared_bag}
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.post("/api/action/prepare")
async def api_prepare_action(req: ActionPrepareRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Pre-flight check and preview generation for shopping actions."""
    if req.user_id != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.shopping_action_orchestrator import action_orchestrator
    try:
        record = await action_orchestrator.request_action(
            action_type=req.action_type,
            user_id=buyer.user_id,
            item=req.item,
            quantity=req.quantity,
            proposed_amount=req.proposed_amount,
            buyer_message=req.buyer_message,
            session_id=req.session_id or buyer.session_id,
            task_id=req.task_id,
        )
        await broadcast_to_dashboards({"type": "action_preview_ready", "action_id": record["action_id"], "data": record}, owner_user_id=buyer.user_id)
        return record
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.post("/api/action/confirm")
async def api_confirm_action(req: ActionConfirmRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Confirm and execute an action with cryptographic/UUID nonce verification and policy gatekeeping."""
    if req.user_id != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.shopping_action_orchestrator import action_orchestrator

    # Enforce Production Policy Gatekeeper check
    policy_action = ActionClass.BINDING_FINANCIAL if req.has_specialized_api_approval else ActionClass.WEB_HANDOFF
    decision = check_dispatch(
        channel=DistributionChannel.INTERNAL_TEST_BUILD,
        action=policy_action,
        authenticated=True,
        device_owned=True,
    )
    if decision.manual_handoff:
        logger.info(f"Production Policy Gatekeeper enforced manual handoff: {decision.reason}")
        return {
            "status": "HANDOFF_REQUIRED",
            "action_id": req.action_id,
            "reason": decision.reason,
            "distribution_channel": decision.channel.value,
        }
    if not decision.allowed:
        return JSONResponse(
            status_code=403,
            content={"error": "ACTION_BLOCKED_BY_POLICY", "reason": decision.reason}
        )

    try:
        expected_ver = req.expected_version
        res = await action_orchestrator.confirm_action(
            action_id=req.action_id,
            nonce=req.nonce,
            user_id=buyer.user_id,
            user_oauth_token=req.user_oauth_token,
            has_specialized_api_approval=req.has_specialized_api_approval,
            expected_version=expected_ver,
            require_version_match=True,
        )
        action_payload = {"type": "action_result", "action_id": req.action_id, "data": res}
        await broadcast_to_dashboards(action_payload, owner_user_id=buyer.user_id)
        for s in active_sessions.values():
            if getattr(s, "authenticated_user_id", None) == buyer.user_id or getattr(s, "user_id", None) == buyer.user_id:
                try:
                    await s.send_json(action_payload)
                except Exception:
                    pass
        return res
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.post("/api/action/handoff")
async def api_action_handoff(req: ActionHandoffRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Generate official eBay item web URL handoff for restricted or web-only actions."""
    from backend.actions.ebay_action_adapters import EbayActionAdapter
    try:
        handoff = EbayActionAdapter.generate_handoff(req.item, intent_type=req.action_intent or "OPEN_ITEM")
        await broadcast_to_dashboards({"type": "action_handoff", "data": handoff}, owner_user_id=buyer.user_id)
        return handoff
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

# Phase 7 Guided Purchase Journey & Post-Purchase Endpoints
@app.post("/api/journey/initiate")
async def api_journey_initiate(req: JourneyInitiateRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Initiate a guided purchase journey with full pre-purchase readiness verification."""
    if req.user_id != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.purchase_journey_coordinator import purchase_journey_coordinator
    try:
        journey = await purchase_journey_coordinator.initiate_journey_for_item(
            user_id=buyer.user_id,
            item=req.item,
            quantity=req.quantity,
            selected_variation_aspects=req.selected_variation_aspects,
            session_id=req.session_id or buyer.session_id,
            device_id=req.device_id or buyer.device_id,
            vehicle_context=req.vehicle_context,
        )
        return journey.to_dict()
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.get("/api/journey/{journey_id}")
async def api_journey_get(journey_id: str, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Fetch purchase journey record and current readiness/handoff state."""
    from backend.actions.purchase_journey_coordinator import purchase_journey_coordinator
    journey = purchase_journey_coordinator.get_journey(journey_id)
    if not journey:
        return JSONResponse(status_code=404, content={"error": f"Journey '{journey_id}' not found."})
    if journey.user_id != buyer.user_id:
        return JSONResponse(status_code=403, content={"error": "Access forbidden: Journey user mismatch."})
    return journey.to_dict()

@app.post("/api/journey/{journey_id}/handoff")
async def api_journey_handoff(journey_id: str, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Transition journey to HANDOFF_OPENED and broadcast to connected dashboards/mobile."""
    from backend.actions.purchase_journey_coordinator import purchase_journey_coordinator
    try:
        journey = purchase_journey_coordinator.mark_handoff_opened(journey_id, buyer.user_id)
        await broadcast_to_dashboards({"type": "journey_handoff", "data": journey.to_dict()}, owner_user_id=buyer.user_id)
        return journey.to_dict()
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.post("/api/journey/{journey_id}/outcome")
async def api_journey_outcome(journey_id: str, req: JourneyOutcomeRequest, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Record terminal purchase outcome. Public client calls cannot set is_server_trusted_caller=True."""
    if req.user_id != buyer.user_id:
        raise HTTPException(status_code=403, detail="BUYER_OWNER_MISMATCH")
    from backend.actions.purchase_journey_coordinator import purchase_journey_coordinator, JourneyState
    try:
        state = JourneyState(req.outcome_state)
        journey = purchase_journey_coordinator.record_journey_outcome(
            journey_id=journey_id,
            user_id=buyer.user_id,
            outcome_state=state,
            evidence=req.evidence,
            is_server_trusted_caller=False,
        )
        return journey.to_dict()
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

@app.get("/api/post_purchase/tracking")
async def api_post_purchase_tracking(tracking_number: str, carrier: Optional[str] = None):
    """Resolve carrier tracking portal link."""
    from backend.actions.post_purchase_service import PostPurchaseService
    return PostPurchaseService.resolve_carrier_portal(tracking_number, carrier)

@app.get("/api/post_purchase/return_handoff")
async def api_post_purchase_return_handoff(item_id: str, order_id: Optional[str] = None):
    """Generate official return and cancellation handoff link."""
    from backend.actions.post_purchase_service import PostPurchaseService
    return PostPurchaseService.get_return_cancellation_handoff(item_id, order_id)

@app.post("/api/device/launch_ebay")
async def api_launch_ebay():
    """Directly brings the official eBay app to the foreground on all connected phones."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    for sess in active_sessions.values():
        try:
            await sess.open_app_on_phone("com.ebay.mobile")
        finally:
            await sess.send_json({"type": "task_status", "status": "idle", "message": "App launch finished."})
    return {"status": "dispatched", "package": "com.ebay.mobile", "devices": len(active_sessions)}

@app.post("/api/device/open_item")
async def api_open_item(req: OpenItemRequest):
    """Opens a specific item directly on the connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
        
    log_event("MOBILE EXEC", f"Opening selected item on phone: '{req.title[:45]}...'")
    
    from artemis.gateway.pipeline import get_last_active_state
    active_st = get_last_active_state()
    for it in active_st.get("items", []):
        if it.get("itemWebUrl") == req.url or it.get("itemAffiliateWebUrl") == req.url:
            active_st["active_selected_item"] = it
            break
            
    for sess in active_sessions.values():
        sess.active_state = active_st
        try:
            await sess.open_item_on_phone(req.url, req.title or "Item", package="com.ebay.mobile")
        finally:
            await sess.send_json({"type": "task_status", "status": "idle", "message": "Open-item action finished."})
        
    return {"status": "dispatched", "devices": len(active_sessions)}

def _owned_sessions_for_buyer(buyer: BuyerPrincipal) -> List[MobileSession]:
    """Return connected MobileSession objects strictly owned by the authenticated buyer."""
    return [
        sess for sess in active_sessions.values()
        if getattr(sess, "connected", True)
        and (getattr(sess, "authenticated_user_id", None) or getattr(sess, "user_id", None)) == buyer.user_id
    ]

@app.post("/api/device/request_screen")
async def api_request_screen(buyer: BuyerPrincipal = Depends(require_buyer)):
    """Triggers an atomic screen capture request strictly on the authenticated buyer's own phone(s)."""
    owned = _owned_sessions_for_buyer(buyer)
    if not owned:
        return JSONResponse(status_code=404, content={"error": "No physical phone connected for this buyer"})
        
    for sess in owned:
        await sess.request_screen()
    return {"status": "requested", "devices": len(owned)}

@app.post("/api/device/speak")
async def api_speak(req: SpeakRequest):
    """Sends arbitrary speech text to the phone's Android TTS speaker."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
        
    for sess in active_sessions.values():
        await sess.send_json({"type": "speak", "text": req.text})
    return {"status": "spoken", "devices": len(active_sessions)}

@app.post("/api/device/tap_item")
async def api_tap_item(req: Request):
    """Physically taps a detected product on the connected phone screen by index."""
    try:
        data = await req.json()
        idx = int(data.get("index", 1))
    except Exception:
        idx = 1
        
    from artemis.gateway.pipeline import get_last_active_state
    state = get_last_active_state()
    screen_items = state.get("screen_items", [])
    chosen = next((it for it in screen_items if it.get("index") == idx), (screen_items[0] if screen_items else None))
    
    target_sessions = list(active_sessions.values())[::-1]
    if chosen and chosen.get("tap_x") and chosen.get("tap_y"):
        for sess in target_sessions:
            await sess.tap_screen_point(chosen["tap_x"], chosen["tap_y"], f"Tap item #{idx}")
            title = chosen.get("title", f"item {idx}")
            await sess.send_json({"type": "speak", "text": f"Opening {title} on your screen!"})
            return {"status": "tapped", "item": chosen}
        
    # If no screen coordinates in memory, tap center
    for sess in target_sessions:
        y_pos = 650 if idx == 1 else 980
        await sess.tap_screen_point(360, y_pos, f"Tap item #{idx} fallback")
        return {"status": "tapped_fallback", "index": idx}
        
    return JSONResponse(status_code=400, content={"error": "No phone connected to tap"})

@app.post("/api/device/scroll_down")
async def api_scroll_down():
    """Scrolls down on the connected phone screen to reveal off-screen buying options."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    for sess in active_sessions.values():
        await sess.scroll_down()
    return {"status": "scrolled_down", "devices": len(active_sessions)}

@app.post("/api/device/swipe")
async def api_swipe(req: Request):
    """Executes arbitrary swipe gesture on connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    data = await req.json()
    x1 = float(data.get("x1", 360))
    y1 = float(data.get("y1", 800))
    x2 = float(data.get("x2", 360))
    y2 = float(data.get("y2", 400))
    dur = int(data.get("duration", 350))
    for sess in active_sessions.values():
        await sess.swipe(x1, y1, x2, y2, dur)
    return {"status": "swiped", "devices": len(active_sessions)}

@app.post("/api/device/back")
async def api_press_back():
    """Presses the Android back button on the connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    for sess in active_sessions.values():
        await sess.press_back()
    return {"status": "back_pressed", "devices": len(active_sessions)}

@app.post("/api/device/tap")
async def api_tap(req: Request):
    """Dispatches physical screen tap at (x, y) on connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    data = await req.json()
    x = int(data.get("x", 360))
    y = int(data.get("y", 1075))
    desc = data.get("description", "Tap on screen")
    for sess in active_sessions.values():
        await sess.tap_screen_point(x, y, desc)
    return {"status": "tapped", "x": x, "y": y}

@app.post("/api/device/buy_it_now")
async def api_buy_it_now():
    """Physically taps the 'Buy It Now' button in the official eBay app on the connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    for sess in active_sessions.values():
        await sess.buy_it_now_on_phone()
    return {"status": "buy_it_now_tapped", "devices": len(active_sessions)}

@app.post("/api/device/buying_options")
async def api_buying_options():
    """Physically taps the 'Buying options' button in the official eBay app on the connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    res = {}
    for sess in active_sessions.values():
        res = await sess.open_buying_options_on_phone()
    return {"status": "buying_options_tapped", "result": res, "devices": len(active_sessions)}

@app.post("/api/device/add_to_cart")
async def api_add_to_cart():
    """Physically taps the 'Add to cart' button in the official eBay app on the connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    for sess in active_sessions.values():
        await sess.add_to_cart_on_phone()
    return {"status": "add_to_cart_tapped", "devices": len(active_sessions)}

@app.post("/api/device/add_to_watchlist")
async def api_add_to_watchlist():
    """Physically taps the 'Add to Watchlist' button on the connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    for sess in active_sessions.values():
        await sess.add_to_watchlist_on_phone()
    return {"status": "add_to_watchlist_tapped", "devices": len(active_sessions)}

@app.post("/api/device/make_offer")
async def api_make_offer(req: Request):
    """Physically taps 'Make Offer' on the connected phone and optionally enters offer amount."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    data = {}
    try:
        data = await req.json()
    except Exception:
        pass
    offer_amount = data.get("offer_amount")
    res = {}
    for sess in active_sessions.values():
        res = await sess.make_offer_on_phone(offer_amount=offer_amount)
    return {"status": "make_offer_tapped", "result": res, "devices": len(active_sessions)}

@app.post("/api/device/handle_dialog")
async def api_handle_dialog(req: Request):
    """Handles an active modal dialog on the connected phone by tapping OK or Cancel."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    data = {}
    try:
        data = await req.json()
    except Exception:
        pass
    action = data.get("action", "ok")
    res = {}
    for sess in active_sessions.values():
        res = await sess.tap_modal_button(action=action)
    return {"status": "dialog_handled", "result": res, "action": action, "devices": len(active_sessions)}

@app.post("/api/device/select_variant")
async def api_select_variant(req: Request):
    """Selects a variant (Size, Color, etc.) on the currently viewed item."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    data = await req.json()
    v_type = data.get("type", "Size")
    v_val = data.get("value", "")
    for sess in active_sessions.values():
        await sess.select_variant_on_phone(v_type, v_val)
    return {"status": "variant_selected", "type": v_type, "value": v_val}

@app.post("/api/device/set_quantity")
async def api_set_quantity(req: Request):
    """Sets the purchase quantity on the currently viewed item on the connected phone."""
    if not active_sessions:
        return JSONResponse(status_code=400, content={"error": "No physical phone connected"})
    data = await req.json()
    qty = int(data.get("quantity", 1))
    for sess in active_sessions.values():
        await sess.set_quantity_on_phone(qty)
    return {"status": "quantity_updated", "quantity": qty, "devices": len(active_sessions)}

@app.post("/api/device/apply_filters")
async def api_apply_filters(req: Request):
    """Applies filter constraints on the eBay app on the connected phone."""
    if len(active_sessions) != 1:
        return JSONResponse(status_code=409, content={"error": "Exactly one connected phone is required"})
    data = await req.json()
    if not isinstance(data, dict):
        return JSONResponse(status_code=400, content={"error": "Filter constraints must be an object"})
    sess = next(iter(active_sessions.values()))
    res = await sess.run_native_filter_controls(data)
    return JSONResponse(status_code=409 if res.get("status") == "BUSY" else 200,
                        content={"status": res["status"], "result": res, "devices": 1})

@app.get("/api/observability/traces")
async def api_get_traces(buyer: BuyerPrincipal = Depends(require_buyer)):
    """Returns recent search traces strictly scoped to the authenticated buyer."""
    from backend.observability.trace_logger import TraceLogger
    traces = TraceLogger.get_recent_traces(limit=20, user_id=buyer.user_id)
    scoped = [
        t for t in traces
        if isinstance(t, dict) and (t.get("user_id") == buyer.user_id)
    ]
    return {"traces": scoped}

@app.get("/api/observability/metrics")
async def api_get_metrics(scope: str = "buyer", buyer: BuyerPrincipal = Depends(require_buyer)):
    """Returns buyer-scoped search quality metrics by default; global aggregate metrics require an explicit admin user."""
    from backend.observability.metrics import QualityMetrics
    if str(scope or "buyer").lower() == "global":
        raw_admins = os.environ.get("ARTEMIS_ADMIN_USER_IDS", "")
        admin_ids = {u.strip() for u in raw_admins.split(",") if u.strip()}
        if buyer.user_id not in admin_ids:
            return JSONResponse(
                status_code=403,
                content={"error": "Global system metrics require administrator privileges"},
            )
        return {"scope": "global", "metrics": QualityMetrics.get_summary()}
    return {"scope": "buyer", "user_id": buyer.user_id, "metrics": QualityMetrics.get_summary(user_id=buyer.user_id)}

@app.get("/api/device/elements")
async def api_get_elements(buyer: BuyerPrincipal = Depends(require_buyer)):
    """Returns raw accessibility elements strictly from the authenticated buyer's own phone screen."""
    owned = _owned_sessions_for_buyer(buyer)
    for sess in owned[::-1]:
        elems = getattr(sess, "latest_elements", [])
        return {
            "device": sess.model,
            "element_count": len(elems),
            "elements": elems
        }
    return {"elements": []}


@app.post("/api/device/observe")
async def api_observe_device(buyer: BuyerPrincipal = Depends(require_buyer)):
    """A correlated fresh observation strictly for the authenticated buyer's own phone."""
    owned = _owned_sessions_for_buyer(buyer)
    if len(owned) != 1:
        status = 404 if len(owned) == 0 else 409
        return JSONResponse(status_code=status, content={"error": "Exactly one connected phone owned by this buyer is required"})
    session = owned[0]
    nodes = await session.get_fresh_elements(max_wait=8)
    return {"device": session.model, "revision": session.screen_revision, "elements": nodes}


@app.get("/api/device/filter_graph")
async def api_filter_graph(buyer: BuyerPrincipal = Depends(require_buyer)):
    """Returns the native filter graph strictly for the authenticated buyer's own phone."""
    owned = _owned_sessions_for_buyer(buyer)
    if len(owned) != 1:
        status = 404 if len(owned) == 0 else 409
        return JSONResponse(status_code=status, content={"error": "Exactly one connected phone owned by this buyer is required"})
    session = owned[0]
    await session.get_fresh_elements(max_wait=8)
    return session.ensure_native_menu_graph().export()


@app.post("/api/device/discover_filters")
async def api_discover_filters(req: Request):
    if len(active_sessions) != 1:
        return JSONResponse(status_code=409, content={"error": "Exactly one connected phone is required"})
    data = await req.json()
    if not isinstance(data, dict):
        return JSONResponse(status_code=422, content={"error": "Expected a JSON object"})
    targets = data.get("targets", [])
    if (not isinstance(targets, list) or len(targets) > 8 or
            any(not isinstance(t, (str, list)) or not t or
                (isinstance(t, list) and (len(t) > 4 or any(not isinstance(v, str) or not v for v in t))) for t in targets)):
        return JSONResponse(status_code=422, content={"error": "targets must contain up to 8 nonempty labels or paths of up to 4 labels"})
    session = next(iter(active_sessions.values()))
    result = await session.discover_native_filters(targets)
    return JSONResponse(status_code=409 if result["status"] == "BUSY" else 200, content=result)

@app.get("/api/device/screen")
async def api_get_screen(device_id: Optional[str] = None, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Returns the latest non-sensitive screenshot as image/png strictly for an owned device."""
    target_sessions = _owned_sessions_for_buyer(buyer)
    if device_id:
        target_sessions = [s for s in target_sessions if s.device_id == device_id]

    for sess in target_sessions[::-1]:
        if getattr(sess, "sensitive_screen_detected", False) or getattr(sess, "manual_control_active", False):
            continue
        if sess.latest_screenshot_base64:
            try:
                clean = sess.latest_screenshot_base64
                if "," in clean:
                    clean = clean.split(",", 1)[1]
                img_bytes = base64.b64decode(clean)
                return Response(content=img_bytes, media_type="image/png")
            except Exception:
                pass
    return JSONResponse(status_code=404, content={"error": "No live screen snapshot available for verified device"})

class WebSocketTicketManager:
    """PostgreSQL and SQLite backed distributed single-use WebSocket connection tickets.

    Guarantees:
    1. Authenticated ticket issuance bound to user_id / session / device_id / channel.
    2. Short expiry (default 60 seconds).
    3. Atomic single-use consumption across multiple backend workers via atomic SQL UPDATE.
    4. Replay rejection across workers.
    5. Token hashes stored in database, never raw credentials.
    """

    def __init__(self, connection_factory: Optional[Callable[[], Any]] = None):
        self._conn_factory = connection_factory
        self.init_schema()

    def _get_connection(self):
        if self._conn_factory:
            return self._conn_factory()
        from artemis.memory.database import db_manager
        return db_manager._get_connection()

    def init_schema(self) -> None:
        try:
            with self._get_connection() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS ws_connection_tickets (
                        ticket_hash TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        session_id TEXT,
                        device_id TEXT,
                        channel TEXT,
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        consumed_at REAL,
                        consumed_by_worker TEXT
                    )
                """)
                for col in ("device_id", "channel"):
                    try:
                        conn.execute(f"ALTER TABLE ws_connection_tickets ADD COLUMN IF NOT EXISTS {col} TEXT")
                        conn.commit()
                    except Exception:
                        try:
                            conn.rollback()
                        except Exception:
                            pass
                try:
                    conn.execute("CREATE INDEX IF NOT EXISTS idx_ws_tickets_consumed ON ws_connection_tickets(consumed_at)")
                    conn.commit()
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
        except Exception as exc:
            logger.warning(f"Error initializing ws_tickets schema: {exc}")

    def create_ticket(
        self,
        user_id: str = "authenticated_client",
        session_id: Optional[str] = None,
        device_id: Optional[str] = None,
        channel: Optional[str] = "DASHBOARD",
        ttl_seconds: float = 60.0,
    ) -> Dict[str, Any]:
        raw_ticket = f"wst_{secrets.token_urlsafe(32)}"
        ticket_hash = hashlib.sha256(raw_ticket.encode()).hexdigest()
        now = time.time()
        expires_at = now + ttl_seconds
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO ws_connection_tickets (ticket_hash, user_id, session_id, device_id, channel, created_at, expires_at, consumed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (ticket_hash, user_id, session_id, device_id, channel, now, expires_at),
            )
            conn.commit()
        return {"ticket": raw_ticket, "expires_in": int(ttl_seconds), "user_id": user_id, "device_id": device_id, "channel": channel}

    def consume_ticket_record(self, raw_ticket: str, worker_id: str = "gateway_worker") -> Optional[Dict[str, Any]]:
        if not raw_ticket or not str(raw_ticket).strip():
            return None
        ticket_hash = hashlib.sha256(str(raw_ticket).strip().encode()).hexdigest()
        now = time.time()
        with self._get_connection() as conn:
            cur = conn.execute(
                """
                UPDATE ws_connection_tickets
                SET consumed_at = ?,
                    consumed_by_worker = ?
                WHERE ticket_hash = ?
                  AND consumed_at IS NULL
                  AND expires_at > ?
                """,
                (now, worker_id, ticket_hash, now),
            )
            conn.commit()
            if cur.rowcount == 1:
                row = conn.execute("SELECT user_id, session_id, device_id, channel, expires_at FROM ws_connection_tickets WHERE ticket_hash = ?", (ticket_hash,)).fetchone()
                if row:
                    return {
                        "user_id": row["user_id"] if isinstance(row, dict) or hasattr(row, "__getitem__") else row[0],
                        "session_id": row["session_id"] if isinstance(row, dict) or hasattr(row, "__getitem__") else row[1],
                        "device_id": row["device_id"] if isinstance(row, dict) or hasattr(row, "__getitem__") else row[2],
                        "channel": row["channel"] if isinstance(row, dict) or hasattr(row, "__getitem__") else row[3],
                        "expires_at": row["expires_at"] if isinstance(row, dict) or hasattr(row, "__getitem__") else row[4],
                    }
                return {"user_id": "authenticated_client", "session_id": None, "device_id": None, "channel": None, "expires_at": now + 60}
            return None

    def consume_ticket(self, raw_ticket: str, worker_id: str = "gateway_worker") -> bool:
        return self.consume_ticket_record(raw_ticket, worker_id=worker_id) is not None


ws_ticket_manager = WebSocketTicketManager()


@app.post("/api/auth/dev-login")
async def api_dev_login(request: Request, response: Response):
    """Issues a 7-day signed buyer session cookie + token for local/staging dashboard & mobile pairing.
    Strictly disabled when ARTEMIS_ENV=production.
    """
    from backend.core.env_policy import is_production_env
    if is_production_env():
        return JSONResponse(status_code=403, content={"error": "Dev login is disabled in production"})
    body: Dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    uid = str(body.get("user_id") or "mobile_staging_buyer").strip()
    if not uid or len(uid) > 64:
        return JSONResponse(status_code=400, content={"error": "Invalid user_id"})
    from backend.identity.buyer_principal import create_buyer_session
    ttl = 604800  # 7 days
    tok = create_buyer_session(uid, session_id=f"sess-{uid}", ttl_seconds=ttl)
    response.set_cookie(
        "buyer_session",
        tok,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )
    return {"status": "authenticated", "user_id": uid, "token": tok, "expires_in": ttl}


@app.post("/api/auth/ws-ticket")
async def create_ws_ticket(request: Request, buyer: BuyerPrincipal = Depends(require_buyer)):
    """Generates a secure, single-use, 60-second connection ticket for WebSocket auth.

    Avoids exposing long-lived buyer auth tokens in query strings, access logs, or browser histories.
    """
    channel = request.query_params.get("channel") or request.headers.get("x-ws-channel") or "DASHBOARD"
    device_id = request.query_params.get("device_id") or request.headers.get("x-device-id") or buyer.device_id
    ticket_payload = ws_ticket_manager.create_ticket(
        user_id=buyer.user_id,
        session_id=buyer.session_id,
        device_id=device_id,
        channel=channel,
        ttl_seconds=60.0,
    )
    return ticket_payload


def _verify_ws_credential(websocket: WebSocket) -> Optional[BuyerPrincipal]:
    """Verifies WebSocket credentials strictly via signed BuyerPrincipal or single-use DB CAS ticket.
    NEVER allows a shared GATEWAY_AUTH_TOKEN + x-user-id header to impersonate a human buyer.
    """
    # 1. Header-based buyer session token
    auth_hdr = websocket.headers.get("authorization", "")
    bearer_tok = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    for hdr_tok in (bearer_tok, websocket.headers.get("x-buyer-session", "").strip()):
        if hdr_tok:
            try:
                return verify_buyer_session(hdr_tok)
            except Exception:
                pass

    # 2. Short-lived single-use ticket (distributed DB CAS validation)
    ticket = (
        websocket.query_params.get("ticket")
        or websocket.headers.get("x-auth-ticket")
        or websocket.query_params.get("token")
    )
    if ticket and ticket.startswith("wst_"):
        claims = ws_ticket_manager.consume_ticket_record(ticket, worker_id="gateway_worker")
        if claims and claims.get("user_id"):
            uid = str(claims["user_id"])
            return BuyerPrincipal(
                user_id=uid,
                session_id=claims.get("session_id") or f"sess_{uid}",
                device_id=claims.get("device_id"),
                expires_at=int(claims.get("expires_at") or (time.time() + 900)),
            )

    # 3. Signed buyer session cookie
    cookie_token = websocket.cookies.get("buyer_session")
    if cookie_token:
        try:
            return verify_buyer_session(cookie_token)
        except Exception:
            pass

    return None


@app.websocket("/ws/dashboard")
async def dashboard_websocket(websocket: WebSocket):
    """Real-time monitoring stream for the Mission Control web dashboard with per-owner isolation."""
    principal = _verify_ws_credential(websocket)
    if not principal:
        await websocket.close(code=1008, reason="Unauthorized")
        return
    await websocket.accept()
    active_dashboards.add(websocket)
    registered_dashboards[websocket] = principal
    try:
        # Initial state payload
        device_info = None
        owner_sessions = _owned_sessions_for_buyer(principal)
        latest_sess = owner_sessions[-1] if owner_sessions else None
        if latest_sess:
            device_info = {
                "model": latest_sess.model,
                "os": latest_sess.os_version,
                "width": latest_sess.width,
                "height": latest_sess.height,
                "device_id": latest_sess.device_id,
                "connected": getattr(latest_sess, "connected", True),
            }
            if latest_sess.latest_screenshot_base64 and not getattr(latest_sess, "sensitive_screen_detected", False):
                await websocket.send_text(json.dumps({
                    "type": "screen_frame",
                    "image": f"data:image/png;base64,{latest_sess.latest_screenshot_base64}"
                }))
                
        owner_logs = [e for e in log_buffer if e.get("user_id") == principal.user_id][-50:]
        await websocket.send_text(json.dumps({
            "type": "init",
            "device": device_info,
            "logs": owner_logs,
        }))
        
        while True:
            raw = await websocket.receive_text()
            if raw == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
            elif raw == "request_screen":
                # Strictly request screen ONLY from devices owned by this authenticated buyer
                current_owner_sessions = [
                    s for s in active_sessions.values()
                    if getattr(s, "authenticated_user_id", None) == principal.user_id
                    or getattr(s, "user_id", None) == principal.user_id
                ]
                for sess in current_owner_sessions:
                    await sess.request_screen()
    except WebSocketDisconnect:
        pass
    finally:
        active_dashboards.discard(websocket)
        registered_dashboards.pop(websocket, None)

@app.websocket("/ws")
async def phone_websocket_endpoint(websocket: WebSocket):
    """Primary WebSocket endpoint connecting to physical Android AutoMobiusHelper."""
    principal = _verify_ws_credential(websocket)
    if not principal:
        logger.warning("Unauthorized phone connection attempt (credentials rejected, token redacted from logs)")
        await websocket.close(code=1008, reason="Unauthorized: invalid security credentials")
        return

    subprotocol = websocket.headers.get("sec-websocket-protocol")
    if subprotocol and _authorized(subprotocol):
        await websocket.accept(subprotocol=subprotocol)
    else:
        await websocket.accept()
    session = MobileSession(websocket)
    session.authenticated_user_id = principal.user_id
    session.verified_device_id = principal.device_id
    session.connected = True
    active_sessions[session.session_id] = session
    logger.info(f"New phone WebSocket connection established (Session: {session.session_id}, Owner: {session.authenticated_user_id})")
    
    try:
        while True:
            raw_text = await websocket.receive_text()
            try:
                msg = json.loads(raw_text)
            except Exception:
                logger.warning(f"Invalid JSON received from phone: {raw_text[:100]}")
                continue
                
            msg_type = msg.get("type", "")
            
            if msg_type == "register":
                await session.handle_register(msg)
                active_sessions.pop(session.connection_id, None)
                active_sessions[session.session_id] = session
                # Prune older dead/duplicate sessions for this exact device and owner
                for sid, s in list(active_sessions.items()):
                    if sid != session.session_id and s.device_id == session.device_id and s.user_id == session.user_id:
                        logger.info(f"Pruning stale session {sid} for re-registered device {session.device_id} (owner: {session.user_id})")
                        active_sessions.pop(sid, None)
                log_event("DEVICE", f"📱 Physical Android Device Connected: {session.model} ({session.width}x{session.height})")
                await broadcast_to_dashboards({
                    "type": "device_status",
                    "connected": True,
                    "device": {
                        "model": session.model,
                        "os": session.os_version,
                        "width": session.width,
                        "height": session.height,
                        "device_id": session.device_id,
                    }
                })
                
            elif msg_type == "screen_response":
                # Resolve device waiters before dashboard I/O; a slow viewer must not
                # make an already received observation appear to have timed out.
                if msg.get("sensitive_screen") or msg.get("screenshot_suppressed"):
                    session.sensitive_screen_detected = True
                    session.manual_control_active = True
                    session.cancel_pending_tasks()
                    session.latest_screenshot_base64 = None
                    log_event("PRIVACY", f"🔒 Sensitive screen barrier detected ({msg.get('barrier_type')}). Screenshot and XML suppressed. Manual takeover active.")
                    await broadcast_to_dashboards({
                        "type": "manual_takeover",
                        "status": "MANUAL_TAKEOVER_REQUIRED",
                        "barrier_type": msg.get("barrier_type"),
                        "reason": msg.get("sensitive_reason"),
                    })
                else:
                    if "elements" in msg:
                        session.latest_elements = msg["elements"]
                    if "xml" in msg:
                        session.latest_xml = msg["xml"]
                    b64 = msg.get("screenshot_base64") or msg.get("screenshot")
                    if b64:
                        session.latest_screenshot_base64 = b64
                        _screen_owner = getattr(session, "authenticated_user_id", None) or getattr(session, "user_id", None)
                        await broadcast_screen(b64, owner_user_id=_screen_owner)
                        try:
                            clean_b64 = b64.split(",", 1)[1] if "," in b64 else b64
                            with open("latest_phone_screen.png", "wb") as f:
                                f.write(base64.b64decode(clean_b64))
                        except Exception:
                            pass
                session.accept_screen_response(msg)

            elif msg_type == "manual_takeover":
                status = msg.get("status", "MANUAL_TAKEOVER_REQUIRED")
                barrier = msg.get("barrier_type", "SENSITIVE_BARRIER")
                reason = msg.get("reason", "Manual takeover required.")
                session.manual_control_active = True
                session.cancel_pending_tasks()
                session.latest_screenshot_base64 = None
                log_event("TAKEOVER", f"✋ Manual takeover triggered on device: {status} ({barrier})")
                from backend.actions.shopping_action_orchestrator import action_orchestrator
                act_id = msg.get("action_id")
                if act_id:
                    await action_orchestrator.trigger_manual_takeover(
                        action_id=act_id,
                        reason=reason,
                        barrier_type=barrier,
                        user_id=getattr(session, "user_id", "mobile_user"),
                        package_name=msg.get("package"),
                        activity_name=msg.get("activity"),
                    )
                await broadcast_to_dashboards(msg)

            elif msg_type == "resume_request":
                from backend.actions.shopping_action_orchestrator import action_orchestrator
                act_id = msg.get("action_id", "")
                is_sensitive = session.sensitive_screen_detected
                res = await action_orchestrator.request_safe_resume(
                    action_id=act_id,
                    user_id=getattr(session, "user_id", "mobile_user"),
                    is_screen_sensitive=is_sensitive,
                    barrier_type="SENSITIVE_SCREEN" if is_sensitive else None,
                )
                if res.get("status") == "RESUME_CONFIRMED":
                    session.manual_control_active = False
                await session.send_json({"type": "manual_takeover", "status": res.get("status"), "data": res})
                await broadcast_to_dashboards({"type": "manual_takeover", "status": res.get("status"), "data": res})
            elif msg_type == "action_result":
                session.accept_action_result(msg)
                success = msg.get("success", False)
                err = msg.get("error")
                log_event("MOBILE EXEC", f"Phone executed action: {'SUCCESS' if success else 'FAILED (' + str(err) + ')'}")
                # Action callers request their own observations. Do not add three
                # competing captures for every filter tap/scroll acknowledgement.
                
            elif msg_type == "user_prompt":
                prompt = msg.get("prompt", "")
                log_event("VOICE IN", f"Spoken prompt from phone: '{prompt}'")
                session.track_task(asyncio.create_task(session.handle_user_prompt(prompt)))

            elif msg_type == "confirm_action":
                from backend.actions.shopping_action_orchestrator import action_orchestrator
                act_id = msg.get("action_id", "")
                caller_user_id = getattr(session, "authenticated_user_id", None) or getattr(session, "user_id", None)
                msg_user_id = msg.get("user_id")
                if msg_user_id and caller_user_id and msg_user_id != caller_user_id:
                    logger.warning(f"WebSocket action confirmation user mismatch: {msg_user_id} != {caller_user_id}")
                    await session.send_json({"type": "action_result", "action_id": act_id, "data": {"status": "FAILED", "error": "BUYER_OWNER_MISMATCH"}})
                    continue
                target_user_id = caller_user_id or msg_user_id or "mobile_user"
                raw_version = msg.get("expected_version")
                if raw_version is None or isinstance(raw_version, bool) or type(raw_version) is not int or raw_version < 0:
                    logger.warning(f"WebSocket action confirmation rejected: expected_version missing or invalid: {raw_version}")
                    await session.send_json({
                        "type": "action_result",
                        "action_id": act_id,
                        "data": {
                            "status": "FAILED",
                            "error": "EXPECTED_VERSION_REQUIRED"
                        }
                    })
                    continue
                expected_ver = raw_version
                res = await action_orchestrator.confirm_action(
                    action_id=act_id,
                    nonce=msg.get("nonce", ""),
                    user_id=target_user_id,
                    user_oauth_token=msg.get("user_oauth_token"),
                    has_specialized_api_approval=msg.get("has_specialized_api_approval", False),
                    expected_version=expected_ver,
                    require_version_match=True,
                )
                conf_payload = {"type": "action_result", "action_id": act_id, "data": res}
                await session.send_json(conf_payload)
                await broadcast_to_dashboards(conf_payload, owner_user_id=target_user_id)

            elif msg_type == "bag_request":
                from backend.actions.shopping_bag import bag_manager
                u_id = getattr(session, "authenticated_user_id", None) or getattr(session, "user_id", None)
                if not u_id:
                    await session.send_json({"type": "bag_response", "error": "Unauthenticated bag request"})
                    continue
                req_action = msg.get("action", "get")
                if req_action == "clear":
                    bag_data = bag_manager.clear_bag(u_id)
                else:
                    bag_data = bag_manager.get_bag(u_id)
                await session.send_json({"type": "bag_response", "user_id": u_id, "bag": bag_data})
                
            elif msg_type == "ping":
                await session.send_json({"type": "pong"})
                
            elif msg_type == "stop_task":
                await session.stop_filter_discovery()
                logger.info(f"Task stop requested by phone: {session.device_id}")
                log_event("MOBILE", "🛑 User double-tapped Floating Orb: Active task stopped & reset for new command.")
                
                # Reset active state memory
                if session.active_state:
                    session.active_state.pop("active_selected_item", None)
                    session.active_state.pop("checkout_pending_confirmation", None)
                from artemis.gateway.pipeline import get_last_active_state
                last_st = get_last_active_state()
                if last_st:
                    last_st.pop("active_selected_item", None)
                    last_st.pop("checkout_pending_confirmation", None)
                    
                await session.send_json({
                    "type": "task_status",
                    "status": "ready",
                    "message": "Ready for new command. Tap orb to speak.",
                })
                await broadcast_to_dashboards({
                    "type": "task_status",
                    "status": "idle",
                    "message": "Task stopped by user. Ready for new query.",
                })
                
            else:
                logger.debug(f"Unhandled phone message type: {msg_type}")
                
    except WebSocketDisconnect:
        logger.info(f"Phone disconnected (Session: {session.session_id})")
        log_event("DEVICE", f"❌ Android Device Disconnected: {session.model or session.device_id}")
        await broadcast_to_dashboards({
            "type": "device_status",
            "connected": False,
        })
    except Exception as e:
        logger.error(f"WebSocket session error: {e}")
    finally:
        session.connected = False
        await session.stop_filter_discovery()
        from artemis.memory.database import db_manager
        db_manager.disconnect_connection(session.connection_id)
        for future in set(session._action_waiters.values()) | set(session._screen_waiters.values()):
            if not future.done():
                future.set_exception(RuntimeError("Phone disconnected during mobile execution"))
        active_sessions.pop(session.session_id, None)
        active_sessions.pop(session.connection_id, None)
