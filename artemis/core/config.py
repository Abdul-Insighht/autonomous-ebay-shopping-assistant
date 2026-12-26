import os
from pathlib import Path
from dotenv import load_dotenv

# Load root or local .env file
root_dir = Path(__file__).resolve().parent.parent.parent
load_dotenv(Path(os.getenv("ARTEMIS_ENV_FILE", str(root_dir / ".env"))), override=False)

class Settings:
    # Project & Gateway
    PROJECT_NAME: str = "Autonomous eBay Shopping Assistant"
    VERSION: str = "1.0.0"
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))
    GATEWAY_AUTH_TOKEN: str = os.getenv("GATEWAY_AUTH_TOKEN", "")
    
    # Gemini / Google LLM (Core Brain vs Voice Layer strictly separated)
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
    GEMINI_CORE_MODEL: str = os.getenv("GEMINI_CORE_MODEL", "gemini-3.8-flash")
    GEMINI_LITE_MODEL: str = os.getenv("GEMINI_LITE_MODEL", "gemini-3.5-flash-lite")
    GEMINI_LIVE_MODEL: str = os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live")
    
    # OpenAI / Weights & Biases Serverless Inference (Optional backup only when enabled)
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "https://api.inference.wandb.ai/v1")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "meta-llama/Llama-3.3-70B-Instruct")
    ALLOW_OPENAI_FALLBACK: bool = os.getenv("ALLOW_OPENAI_FALLBACK", "1").lower() in ("1", "true", "yes")
    
    # eBay API Credentials
    EBAY_APP_ID: str = os.getenv("EBAY_APP_ID", "")
    EBAY_CERT_ID: str = os.getenv("EBAY_CERT_ID", "")
    EBAY_RU_NAME: str = os.getenv("EBAY_RU_NAME", "")
    EBAY_ENVIRONMENT: str = os.getenv("EBAY_ENVIRONMENT", "production").lower()
    EBAY_MARKETPLACE_ID: str = os.getenv("EBAY_MARKETPLACE_ID", "EBAY_US")

    # Phase Boundary Capability Gates (Disabled by default; Phase 7 explicit server authorization)
    PHASE_7_PURCHASE_COMMITMENTS_ENABLED: bool = os.getenv("PHASE_7_PURCHASE_COMMITMENTS_ENABLED", "0").lower() in ("1", "true", "yes")

    @property
    def EBAY_MARKETPLACE(self) -> str:
        return self.EBAY_MARKETPLACE_ID
    
    # Endpoints
    @property
    def ebay_oauth_url(self) -> str:
        if self.EBAY_ENVIRONMENT == "sandbox":
            return "https://api.sandbox.ebay.com/identity/v1/oauth2/token"
        return "https://api.ebay.com/identity/v1/oauth2/token"
        
    @property
    def ebay_browse_api_url(self) -> str:
        if self.EBAY_ENVIRONMENT == "sandbox":
            return "https://api.sandbox.ebay.com/buy/browse/v1/item_summary/search"
        return "https://api.ebay.com/buy/browse/v1/item_summary/search"

    @property
    def has_ebay_credentials(self) -> bool:
        return bool(self.EBAY_APP_ID and self.EBAY_CERT_ID and "your_" not in self.EBAY_APP_ID)

settings = Settings()
