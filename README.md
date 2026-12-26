# 🛍️ Autonomous eBay Shopping Assistant

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![eBay API](https://img.shields.io/badge/eBay-Browse%20%26%20Taxonomy%20APIs-E53238)](https://developer.ebay.com/)
[![WebSockets](https://img.shields.io/badge/Mobile-WebSocket%20Automation-0891B2)](https://github.com/Abdul-Insighht/autonomous-ebay-shopping-assistant)


> **Ultra-Low Latency Dual-Engine Autonomous Shopping Assistant with Android Floating Orb Integration & Official eBay Browse API.**

---

## 🌟 Overview

The **Autonomous eBay Shopping Assistant** is a purpose-built, high-reliability mobile e-commerce platform. It integrates a native Android Floating Orb overlay with a cloud/local gateway server that communicates directly with the **official eBay Browse API** (`/buy/browse/v1/item_summary/search`).

The implementation combines conversational buying advice, live eBay Browse/Taxonomy discovery, multi-signal complete-product validation, and evidence-grounded top-3 comparison. It is an **advanced staging prototype** under active development:
- **Verified:** Deterministic regression & Alexa-style E2E acceptance suite (`303+` tests passing, `0` failed), live eBay Browse API + Gemini buying advice, and Neon PostgreSQL integration (`9/9`).
- **Explicit Cart & Checkout Boundary:** The eBay Browse Shopping Cart API was removed by eBay (`v1.18.3`) and is explicitly disabled in `backend/ebay/cart_client.py`. ARTEMIS maintains a local shortlist/bag and guides buyers to explicit-confirmation eBay listing handoff — it never claims eBay Cart sync or autonomous payment/order placement.
- **Not Yet Certified:** Physical Android end-to-end UI execution and authorized eBay checkout completion remain in progress.

---

## 🚀 Key Highlights & 7-Stage Pipeline

```
[User Voice Input] ──► [AI Constraint Parser] ──► [Aspect Compiler] ──► [eBay Browse API]
                                                                                │
[Android TTS & Deep Link] ◄── [Decision Ranker] ◄── [Local Python Validator] ◄──┘
```

1. **Stage 1 (Voice / Text Capture)**: Captures natural language user requests via Android Floating Orb or Web Dashboard.
2. **Stage 2 (AI Constraint Parser)**: Uses Google Gemini Flash (with deterministic regex fallback) to extract category, price ceiling, and hardware aspect filters.
3. **Stage 3 (Aspect Compiler)**: Compiles structured constraints into official eBay `aspect_filter` and `filter` query parameters (e.g. `categoryId:177,RAM Size:{16 GB},SSD Capacity:{512 GB}`).
4. **Stage 4 (eBay Browse API Execution)**: Directly queries eBay US / Global inventory with sub-second execution (~800ms) over official HTTPS REST.
5. **Stage 5 (Deterministic Integrity Validator)**: Local Python verification engine eliminating deceptive/defective listings ("for parts", "broken screen", "box only"), enforcing hard price ceilings, and verifying exact SSD/RAM integrity.
6. **Stage 6 (Decision Ranker)**: Retains marketplace order or applies an explicitly requested price order when currencies are comparable.
7. **Stage 7 (Voice Synthesis & Deep Link)**: Formulates concise spoken responses for Android TTS and sends direct eBay app deep links (`open_url`).

---

## ⚙️ Configuration & Environment (.env)

Configure your API keys in `Version2_autonomous/.env`:

```ini
# LLM Providers
GEMINI_API_KEY=your_gemini_api_key
OPENAI_API_KEY=your_openai_api_key

# eBay Developer Production Credentials (developer.ebay.com)
EBAY_APP_ID=your_application_id
EBAY_DEV_ID=your_developer_id
EBAY_CERT_ID=your_client_secret_here
EBAY_ENVIRONMENT=production
EBAY_MARKETPLACE_ID=EBAY_US

# Server
HOST=0.0.0.0
PORT=8000
GATEWAY_AUTH_TOKEN=choose_a_unique_secret_locally
```

The gateway requires `GATEWAY_AUTH_TOKEN` for API and WebSocket access. Enter it locally when the dashboard prompts, and configure the same token in the phone helper. Direct device-mutation HTTP endpoints are temporarily disabled until durable authorization and verification are integrated. Missing eBay credentials or network failures are reported as unavailable; production results are not replaced by mock listings.

---

## 🏃 Quick Start

### 1. Launch Gateway Server
Run the batch file from either the root folder or the `Version2_autonomous` folder:
```cmd
start_automobius.bat
```
Or directly with Python:
```bash
python scripts/run_gateway.py
```

### 2. Access Web Mission Control
Open your browser to:
- **Dashboard**: [http://localhost:8000/dashboard](http://localhost:8000/dashboard)
- **Health Check**: [http://localhost:8000/api/health](http://localhost:8000/api/health)
- **Download Android APK**: [http://localhost:8000/download-apk](http://localhost:8000/download-apk)

### 3. Connect Android Floating Orb
1. Install `AutoMobiusHelper.apk` on your Android device.
2. Grant Accessibility and Overlay permissions.
3. Configure the server IP to point to `ws://<your-pc-ip>:8000/ws`.
4. Tap the floating microphone orb and speak: *"Find me a ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD"*.

---

## 🧪 Testing the Pipeline via CLI

Run the automated end-to-end verification script:
```bash
python scripts/test_ebay_assistant.py
```

---

## 🔒 Security & Privacy
- Zero hardcoded secrets: All credentials are dynamically loaded from `.env`.
- `.env` is explicitly excluded in `.gitignore`.
- OAuth tokens are cached in memory and refreshed proactively before expiration without logging sensitive client secrets.
