import base64
import time
from typing import Optional
import httpx
from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("ebay_auth")

class EbayAuthManager:
    """Manages eBay OAuth 2.0 Client Credentials Application Token."""
    
    def __init__(self):
        self._cached_token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._token_context = None
        self._last_failure_time: float = 0.0
        self._failure_backoff: float = 30.0
        
    def _get_basic_auth_header(self) -> str:
        credentials = f"{settings.EBAY_APP_ID}:{settings.EBAY_CERT_ID}"
        encoded = base64.b64encode(credentials.encode("utf-8")).decode("utf-8")
        return f"Basic {encoded}"

    def invalidate_application_token(self, token: str, environment: str) -> None:
        """Discard only the token rejected for this environment.

        Another request may have refreshed the cache already; that newer token
        must remain valid for its callers.
        """
        context = (environment, settings.EBAY_APP_ID, settings.EBAY_CERT_ID)
        if self._token_context == context and self._cached_token == token:
            self._cached_token = None
            self._token_expires_at = 0.0
        
    async def get_application_token(self, environment=None) -> Optional[str]:
        """Returns valid OAuth token, fetching or refreshing as necessary."""
        if not settings.has_ebay_credentials:
            return None
            
        now = time.time()
        # Fast return None if recently failed (e.g. sandbox/offline backoff)
        if (now - self._last_failure_time) < self._failure_backoff and not self._cached_token:
            return None

        # Return cached token if valid for more than 5 minutes
        environment = environment or settings.EBAY_ENVIRONMENT
        if environment not in {"production", "sandbox"}:
            return None
        context = (environment, settings.EBAY_APP_ID, settings.EBAY_CERT_ID)
        if self._cached_token and self._token_context == context and (self._token_expires_at - now) > 300:
            return self._cached_token
            
        oauth_url = ("https://api.sandbox.ebay.com/identity/v1/oauth2/token" if environment == "sandbox"
                     else "https://api.ebay.com/identity/v1/oauth2/token")
        logger.info(f"Requesting new eBay OAuth token from {oauth_url}...")
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": self._get_basic_auth_header(),
        }
        data = {
            "grant_type": "client_credentials",
            "scope": "https://api.ebay.com/oauth/api_scope",
        }
        
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(oauth_url, headers=headers, data=data)
                if res.status_code == 200:
                    payload = res.json()
                    self._cached_token = payload.get("access_token")
                    self._token_context = context
                    expires_in = payload.get("expires_in", 7200)
                    self._token_expires_at = now + expires_in
                    self._last_failure_time = 0.0
                    logger.info(f"Successfully obtained eBay OAuth token (valid for {expires_in}s)")
                    return self._cached_token
                else:
                    self._last_failure_time = now
                    logger.error(f"eBay OAuth failed with status {res.status_code}")
                    return None
        except Exception as e:
            self._last_failure_time = now
            logger.error(f"Exception during eBay OAuth token generation: {e}")
            return None

    def get_application_token_sync(self, environment=None) -> Optional[str]:
        """Synchronous version of get_application_token for synchronous callers."""
        if not settings.has_ebay_credentials:
            return None
            
        now = time.time()
        if (now - self._last_failure_time) < self._failure_backoff and not self._cached_token:
            return None

        environment = environment or settings.EBAY_ENVIRONMENT
        if environment not in {"production", "sandbox"}:
            return None
        context = (environment, settings.EBAY_APP_ID, settings.EBAY_CERT_ID)
        if self._cached_token and self._token_context == context and (self._token_expires_at - now) > 300:
            return self._cached_token
            
        oauth_url = ("https://api.sandbox.ebay.com/identity/v1/oauth2/token" if environment == "sandbox"
                     else "https://api.ebay.com/identity/v1/oauth2/token")
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": self._get_basic_auth_header(),
        }
        data = {
            "grant_type": "client_credentials",
            "scope": "https://api.ebay.com/oauth/api_scope",
        }
        
        try:
            with httpx.Client(timeout=10.0) as client:
                res = client.post(oauth_url, headers=headers, data=data)
                if res.status_code == 200:
                    payload = res.json()
                    self._cached_token = payload.get("access_token")
                    self._token_context = context
                    expires_in = payload.get("expires_in", 7200)
                    self._token_expires_at = now + expires_in
                    self._last_failure_time = 0.0
                    logger.info(f"Successfully obtained eBay OAuth token (sync) (valid for {expires_in}s)")
                    return self._cached_token
                else:
                    self._last_failure_time = now
                    logger.error(f"eBay OAuth sync failed with status {res.status_code}")
                    return None
        except Exception as e:
            self._last_failure_time = now
            logger.error(f"Exception during sync eBay OAuth token generation: {e}")
            return None

ebay_auth = EbayAuthManager()
