import os
import sys
from pathlib import Path

# Ensure UTF-8 console output on Windows
os.environ["PYTHONIOENCODING"] = "utf-8"
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Set up project root in python search path
root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

os.chdir(root_dir)

from dotenv import load_dotenv
load_dotenv(root_dir / ".env", override=False)

from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("gateway_launcher")

if __name__ == "__main__":
    import uvicorn
    
    logger.info(f"Starting {settings.PROJECT_NAME} v{settings.VERSION}...")
    logger.info(f"Target Marketplace: {settings.EBAY_MARKETPLACE_ID} ({settings.EBAY_ENVIRONMENT})")
    logger.info(f"Dashboard: http://localhost:{settings.PORT}/dashboard")
    logger.info(f"WebSocket: ws://localhost:{settings.PORT}/ws")
    
    uvicorn.run(
        "artemis.gateway.server:app",
        host=settings.HOST,
        port=settings.PORT,
        log_level="info",
        access_log=True,
        timeout_keep_alive=300,
        reload=False,
    )
