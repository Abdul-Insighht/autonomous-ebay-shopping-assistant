"""Modern Mission Control Web Dashboard for Autonomous eBay Shopping Assistant.
Features:
- Dual-Stream Live Execution: Real-time Device Screen Mirror + Live Agent Execution Stream Terminal.
- Bidirectional Execution: Run queries from Web OR Mobile; both execute on device (TTS voice + official eBay app launch).
- Verified Product Inventory Cards with dual-action (Open on Phone / Open on Web).
- Consultative AI Personal Shopper Concierge voice bubble & Proactive Aspect Pills.
"""

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Autonomous eBay Shopping Assistant • Mission Control</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600;700&display=swap" rel="stylesheet">
  <style>
    :root {
      --bg-dark: #080c14;
      --card-bg: #0f172a;
      --card-border: rgba(255, 255, 255, 0.08);
      --card-border-hover: rgba(56, 189, 248, 0.4);
      --accent: #2563eb;
      --accent-light: #38bdf8;
      --accent-glow: rgba(56, 189, 248, 0.15);
      --success: #10b981;
      --warning: #f59e0b;
      --purple: #8b5cf6;
      --danger: #ef4444;
      --text-main: #f8fafc;
      --text-muted: #94a3b8;
      --text-dim: #64748b;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: var(--bg-dark);
      color: var(--text-main);
      font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, sans-serif;
      min-height: 100vh;
      padding: 24px;
      line-height: 1.5;
    }

    .container {
      max-width: 1560px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }

    /* Header */
    header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 16px 24px;
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      backdrop-filter: blur(12px);
    }
    .brand-wrap { display: flex; align-items: center; gap: 16px; }
    .ebay-logo { font-size: 32px; font-weight: 800; letter-spacing: -1.5px; }
    .ebay-logo span.e { color: #e53238; }
    .ebay-logo span.b { color: #0064d2; }
    .ebay-logo span.a { color: #f5af02; }
    .ebay-logo span.y { color: #86b817; }
    .brand-meta h1 { font-size: 20px; font-weight: 800; color: #fff; letter-spacing: -0.3px; }
    .brand-meta p { font-size: 13px; color: var(--text-muted); font-weight: 500; }
    
    .header-actions { display: flex; align-items: center; gap: 12px; }
    .live-status-pill {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      background: rgba(16, 185, 129, 0.12);
      border: 1px solid rgba(16, 185, 129, 0.3);
      padding: 6px 14px;
      border-radius: 999px;
      font-size: 13px;
      font-weight: 700;
      color: var(--success);
    }
    .pulse-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--success);
      box-shadow: 0 0 10px var(--success);
      animation: pulse 2s infinite;
    }
    @keyframes pulse { 0% { opacity: 1; transform: scale(1); } 50% { opacity: 0.4; transform: scale(0.85); } 100% { opacity: 1; transform: scale(1); } }
    
    .btn-apk {
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid var(--card-border);
      color: #fff;
      padding: 7px 16px;
      border-radius: 10px;
      font-size: 13px;
      font-weight: 600;
      text-decoration: none;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: all 0.2s;
    }
    .btn-apk:hover { background: rgba(255, 255, 255, 0.12); border-color: rgba(255, 255, 255, 0.2); }

    /* Search Hero */
    .search-hero {
      background: linear-gradient(135deg, rgba(15, 23, 42, 0.95), rgba(30, 41, 59, 0.5));
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 24px;
      display: flex;
      flex-direction: column;
      gap: 16px;
      box-shadow: 0 8px 32px rgba(0, 0, 0, 0.4);
    }
    .input-label { display: flex; justify-content: space-between; align-items: center; font-size: 14px; font-weight: 700; color: var(--accent-light); }
    .search-bar-row { display: flex; gap: 12px; }
    .main-input {
      flex: 1;
      background: #090e17;
      border: 1px solid rgba(255, 255, 255, 0.12);
      border-radius: 12px;
      padding: 14px 18px;
      font-size: 15px;
      color: #fff;
      font-family: inherit;
      outline: none;
      transition: all 0.2s;
    }
    .main-input:focus { border-color: var(--accent-light); box-shadow: 0 0 16px rgba(56, 189, 248, 0.2); }
    .btn-run {
      background: linear-gradient(135deg, #2563eb, #1d4ed8);
      color: #fff;
      border: none;
      border-radius: 12px;
      padding: 0 28px;
      font-size: 15px;
      font-weight: 700;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 10px;
      transition: all 0.2s;
      white-space: nowrap;
      box-shadow: 0 4px 14px rgba(37, 99, 235, 0.4);
    }
    .btn-run:hover:not(:disabled) { transform: translateY(-1px); box-shadow: 0 6px 20px rgba(37, 99, 235, 0.6); }
    .btn-run:disabled {
      background: linear-gradient(135deg, #1e40af, #1e3a8a);
      cursor: wait;
      opacity: 0.9;
      box-shadow: 0 0 18px rgba(37, 99, 235, 0.35);
    }
    .btn-spinner {
      width: 16px;
      height: 16px;
      border: 2px solid rgba(255, 255, 255, 0.3);
      border-top-color: #ffffff;
      border-radius: 50%;
      animation: btn-spin 0.75s linear infinite;
      display: inline-block;
    }
    @keyframes btn-spin { to { transform: rotate(360deg); } }

    .chips-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .chips-title { font-size: 13px; font-weight: 600; color: var(--text-dim); }
    .quick-chip {
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 8px;
      padding: 5px 12px;
      font-size: 13px;
      color: var(--text-muted);
      cursor: pointer;
      transition: all 0.2s;
      user-select: none;
    }
    .quick-chip:hover { background: rgba(56, 189, 248, 0.12); border-color: rgba(56, 189, 248, 0.3); color: var(--accent-light); }

    /* 7-Stage Pipeline Stepper */
    .pipeline-card {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 14px;
      padding: 14px 20px;
    }
    .pipeline-stepper {
      display: grid;
      grid-template-columns: repeat(7, 1fr);
      gap: 8px;
    }
    .pipe-node {
      background: #090e17;
      border: 1px solid rgba(255, 255, 255, 0.06);
      border-radius: 8px;
      padding: 8px 10px;
      text-align: center;
      transition: all 0.25s;
    }
    .pipe-node.active {
      border-color: var(--accent-light);
      background: rgba(37, 99, 235, 0.2);
      box-shadow: 0 0 16px rgba(56, 189, 248, 0.3);
      animation: pulse-node 1.5s infinite alternate;
    }
    @keyframes pulse-node {
      0% { border-color: rgba(56, 189, 248, 0.4); }
      100% { border-color: #38bdf8; box-shadow: 0 0 18px rgba(56, 189, 248, 0.5); }
    }
    .pipe-step-tag { font-size: 10px; font-weight: 800; color: var(--accent-light); text-transform: uppercase; }
    .pipe-step-title { font-size: 12px; font-weight: 600; color: #fff; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

    /* PRIMARY 2-COLUMN MOBILE COMMAND WORKSPACE: Screen Mirror (Left) | Mobile AI Shopper (Right) */
    .workspace-grid {
      display: grid;
      grid-template-columns: 390px 1fr;
      gap: 24px;
      align-items: start;
    }

    /* Screen Grounded Items Card */
    .screen-items-card {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 18px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .screen-items-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .screen-items-title {
      font-size: 15px;
      font-weight: 700;
      color: #fff;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .screen-items-list {
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .screen-item-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.07);
      border-radius: 12px;
      padding: 14px 16px;
      transition: all 0.2s ease;
    }
    .screen-item-row:hover {
      background: rgba(255, 255, 255, 0.06);
      border-color: rgba(56, 189, 248, 0.35);
      transform: translateY(-1px);
    }
    .screen-item-idx {
      font-size: 12px;
      font-weight: 800;
      padding: 4px 8px;
      border-radius: 6px;
      background: rgba(56, 189, 248, 0.15);
      color: #38bdf8;
      border: 1px solid rgba(56, 189, 248, 0.3);
    }
    .screen-item-details {
      flex: 1;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .screen-item-title {
      font-size: 14px;
      font-weight: 600;
      color: #f8fafc;
      line-height: 1.35;
    }
    .screen-item-meta {
      font-size: 12px;
      color: var(--text-muted);
      display: flex;
      gap: 10px;
      align-items: center;
      flex-wrap: wrap;
    }
    .screen-item-price {
      font-size: 18px;
      font-weight: 800;
      color: #10b981;
    }
    .btn-tap-item {
      padding: 8px 14px;
      background: rgba(56, 189, 248, 0.15);
      border: 1px solid rgba(56, 189, 248, 0.35);
      color: #38bdf8;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      white-space: nowrap;
      transition: all 0.2s;
    }
    .btn-tap-item:hover {
      background: rgba(56, 189, 248, 0.3);
    }

    /* Phone Device Mock Frame */
    .device-mirror-card {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 18px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 14px;
    }
    .mirror-header {
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .mirror-title {
      font-size: 14px;
      font-weight: 700;
      color: #fff;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .phone-badge {
      font-size: 11px;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 6px;
      background: rgba(56, 189, 248, 0.12);
      color: var(--accent-light);
      border: 1px solid rgba(56, 189, 248, 0.25);
    }

    /* Enlarged phone chassis with higher visibility */
    .phone-chassis {
      width: 326px;
      height: 570px;
      background: #000;
      border: 4px solid #1e293b;
      border-radius: 36px;
      position: relative;
      overflow: hidden;
      box-shadow: 0 16px 40px rgba(0, 0, 0, 0.6), inset 0 0 0 2px rgba(255, 255, 255, 0.08);
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .phone-notch {
      position: absolute;
      top: 8px;
      width: 60px;
      height: 12px;
      background: #1e293b;
      border-radius: 10px;
      z-index: 10;
    }
    .phone-screen-img {
      width: 100%;
      height: 100%;
      object-fit: contain;
      display: block;
      background: #090e17;
    }
    .phone-placeholder {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 10px;
      padding: 20px;
      text-align: center;
      color: var(--text-dim);
    }
    .phone-placeholder svg { width: 42px; height: 42px; stroke: var(--text-dim); }
    .phone-placeholder p { font-size: 13px; font-weight: 600; color: var(--text-muted); }
    .phone-placeholder span { font-size: 11px; }

    .mirror-controls {
      width: 100%;
      display: flex;
      gap: 8px;
    }
    .btn-ctrl {
      flex: 1;
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid var(--card-border);
      color: #fff;
      padding: 8px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      transition: all 0.2s;
    }
    .btn-ctrl:hover { background: rgba(56, 189, 248, 0.15); border-color: var(--accent-light); color: var(--accent-light); }

    /* Live Terminal Console - Full-width at the bottom */
    .terminal-card {
      width: 100%;
      margin-top: 24px;
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .terminal-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 14px 20px;
      background: rgba(9, 14, 23, 0.8);
      border-bottom: 1px solid var(--card-border);
    }
    .terminal-title {
      font-size: 14px;
      font-weight: 700;
      color: #fff;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .terminal-actions { display: flex; align-items: center; gap: 10px; }
    .btn-term {
      background: transparent;
      border: 1px solid rgba(255, 255, 255, 0.1);
      color: var(--text-muted);
      padding: 4px 10px;
      border-radius: 6px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
    }
    .btn-term:hover { color: #fff; border-color: rgba(255, 255, 255, 0.25); }

    .terminal-box {
      flex: 1;
      height: 280px;
      background: #05080f;
      padding: 16px;
      overflow-y: auto;
      font-family: 'JetBrains Mono', monospace;
      font-size: 12px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .log-row {
      display: flex;
      align-items: flex-start;
      gap: 10px;
      line-height: 1.5;
    }
    .log-ts { color: var(--text-dim); flex-shrink: 0; font-weight: 500; }
    .log-tag {
      padding: 1px 6px;
      border-radius: 4px;
      font-size: 11px;
      font-weight: 700;
      flex-shrink: 0;
      text-transform: uppercase;
    }
    .tag-stage1 { background: rgba(56, 189, 248, 0.15); color: #38bdf8; }
    .tag-stage2 { background: rgba(139, 92, 246, 0.15); color: #a78bfa; }
    .tag-stage3 { background: rgba(234, 179, 8, 0.15); color: #facc15; }
    .tag-stage4 { background: rgba(16, 185, 129, 0.15); color: #34d399; }
    .tag-stage5 { background: rgba(249, 115, 22, 0.15); color: #fb923c; }
    .tag-stage6 { background: rgba(59, 130, 246, 0.15); color: #60a5fa; }
    .tag-stage7 { background: rgba(236, 72, 153, 0.15); color: #f472b6; }
    .tag-mobile { background: rgba(168, 85, 247, 0.25); color: #c084fc; border: 1px solid rgba(168, 85, 247, 0.4); }
    .tag-device { background: rgba(34, 197, 94, 0.2); color: #4ade80; }
    .log-msg { color: #e2e8f0; word-break: break-word; }

    /* MOBILE-FIRST WORKSPACE: Screen Mirror (Left) | Concierge & Physical Actions (Right) */
    .workspace-grid {
      display: grid;
      grid-template-columns: 360px 1fr;
      gap: 24px;
      align-items: start;
    }
    @media (max-width: 950px) {
      .workspace-grid {
        grid-template-columns: 1fr;
      }
    }

    /* Mobile-Grounded Screen Items Card */
    .screen-items-card {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 20px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .screen-items-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding-bottom: 10px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
      font-size: 14px;
      font-weight: 700;
      color: #fff;
    }
    .screen-items-container {
      display: flex;
      flex-direction: column;
      gap: 12px;
      max-height: 480px;
      overflow-y: auto;
    }
    .screen-item-row {
      display: flex;
      align-items: center;
      gap: 14px;
      background: #0a0f1d;
      border: 1px solid var(--card-border);
      border-radius: 12px;
      padding: 14px 16px;
      transition: all 0.2s;
    }
    .screen-item-row:hover {
      border-color: rgba(56, 189, 248, 0.4);
      background: #0f172a;
      transform: translateY(-1px);
    }
    .screen-item-idx {
      background: rgba(37, 99, 235, 0.25);
      color: #93c5fd;
      font-weight: 800;
      font-size: 13px;
      padding: 4px 10px;
      border-radius: 8px;
      flex-shrink: 0;
    }
    .screen-item-details {
      flex: 1;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .screen-item-title {
      font-size: 14px;
      font-weight: 600;
      color: #f8fafc;
      line-height: 1.35;
    }
    .screen-item-meta {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      font-size: 11px;
      color: #94a3b8;
    }
    .screen-item-price {
      font-size: 18px;
      font-weight: 800;
      color: #10b981;
      white-space: nowrap;
    }
    .btn-tap-item {
      background: rgba(139, 92, 246, 0.18);
      border: 1px solid rgba(139, 92, 246, 0.4);
      color: #c084fc;
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      white-space: nowrap;
      transition: all 0.2s;
    }
    .btn-tap-item:hover {
      background: #8b5cf6;
      color: #fff;
      transform: translateY(-1px);
    }
    .badge {
      font-size: 11px;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 6px;
    }
    .badge-cond { background: rgba(56, 189, 248, 0.12); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.2); }
    .badge-seller { background: rgba(16, 185, 129, 0.12); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.2); }
    .badge-score { background: rgba(250, 204, 21, 0.12); color: #facc15; border: 1px solid rgba(250, 204, 21, 0.2); }

    /* Right: AI Concierge & Specs */
    .concierge-column { display: flex; flex-direction: column; gap: 20px; }
    .speech-bubble-card {
      background: rgba(17, 24, 39, 0.95);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 22px;
    }
    .bubble-header {
      display: flex;
      align-items: center;
      gap: 10px;
      margin-bottom: 12px;
      font-size: 14px;
      font-weight: 700;
      color: #38bdf8;
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }
    .speech-box {
      background: #090e17;
      border-left: 4px solid var(--accent-light);
      border-radius: 8px;
      padding: 16px;
      font-size: 15px;
      line-height: 1.6;
      color: #f1f5f9;
      font-weight: 500;
    }

    /* Direct Mobile Actions Control Center */
    .direct-actions-card {
      background: rgba(17, 24, 39, 0.95);
      border: 1px solid rgba(56, 189, 248, 0.3);
      border-radius: 16px;
      padding: 20px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      box-shadow: 0 10px 30px rgba(0, 0, 0, 0.4);
    }
    .direct-actions-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 14px;
      font-weight: 700;
      color: #38bdf8;
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }
    .action-btn-row {
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
    }
    .btn-action-primary {
      flex: 1.2;
      min-width: 140px;
      background: linear-gradient(135deg, #2563eb, #1d4ed8);
      border: 1px solid rgba(59, 130, 246, 0.6);
      color: #fff;
      font-weight: 700;
      font-size: 14px;
      padding: 11px 16px;
      border-radius: 10px;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      transition: all 0.2s;
    }
    .btn-action-primary:hover {
      background: linear-gradient(135deg, #3b82f6, #2563eb);
      transform: translateY(-2px);
      box-shadow: 0 4px 16px rgba(37, 99, 235, 0.4);
    }
    .btn-action-secondary {
      flex: 1;
      min-width: 120px;
      background: linear-gradient(135deg, #059669, #047857);
      border: 1px solid rgba(16, 185, 129, 0.6);
      color: #fff;
      font-weight: 700;
      font-size: 14px;
      padding: 11px 16px;
      border-radius: 10px;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      transition: all 0.2s;
    }
    .btn-action-secondary:hover {
      background: linear-gradient(135deg, #10b981, #059669);
      transform: translateY(-2px);
      box-shadow: 0 4px 16px rgba(16, 185, 129, 0.4);
    }
    .btn-action-tertiary {
      flex: 1;
      min-width: 120px;
      background: linear-gradient(135deg, #7c3aed, #6d28d9);
      border: 1px solid rgba(139, 92, 246, 0.6);
      color: #fff;
      font-weight: 700;
      font-size: 14px;
      padding: 11px 16px;
      border-radius: 10px;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      transition: all 0.2s;
    }
    .btn-action-tertiary:hover {
      background: linear-gradient(135deg, #8b5cf6, #7c3aed);
      transform: translateY(-2px);
      box-shadow: 0 4px 16px rgba(139, 92, 246, 0.4);
    }
    .btn-action-outline {
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.15);
      color: #f1f5f9;
      font-weight: 600;
      font-size: 13px;
      padding: 11px 14px;
      border-radius: 10px;
      cursor: pointer;
      transition: all 0.2s;
    }
    .btn-action-outline:hover {
      background: rgba(239, 68, 68, 0.15);
      border-color: rgba(239, 68, 68, 0.4);
      color: #f87171;
    }
    .control-sub-row {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      background: #090e17;
      border: 1px solid rgba(255, 255, 255, 0.06);
      padding: 10px 14px;
      border-radius: 10px;
    }
    .control-sub-label {
      font-size: 11px;
      font-weight: 700;
      color: #94a3b8;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      min-width: 65px;
    }
    .qty-stepper {
      display: inline-flex;
      align-items: center;
      background: #020617;
      border: 1px solid rgba(255, 255, 255, 0.15);
      border-radius: 8px;
      overflow: hidden;
    }
    .qty-step-btn {
      background: rgba(255, 255, 255, 0.08);
      border: none;
      color: #fff;
      font-size: 15px;
      font-weight: 700;
      width: 32px;
      height: 32px;
      cursor: pointer;
      transition: background 0.15s;
    }
    .qty-step-btn:hover { background: rgba(56, 189, 248, 0.25); color: #38bdf8; }
    .qty-val-display {
      width: 36px;
      text-align: center;
      font-weight: 800;
      font-size: 14px;
      color: #38bdf8;
    }
    .action-chip {
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.12);
      color: #cbd5e1;
      padding: 5px 12px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s;
    }
    .action-chip:hover {
      background: rgba(56, 189, 248, 0.15);
      border-color: rgba(56, 189, 248, 0.4);
      color: #7dd3fc;
      transform: translateY(-1px);
    }
    .action-chip.active-chip {
      background: rgba(56, 189, 248, 0.25);
      border-color: #38bdf8;
      color: #fff;
    }
    .custom-input-group {
      display: flex;
      gap: 8px;
      align-items: center;
      flex: 1;
    }
    .custom-select {
      background: #0f172a;
      border: 1px solid rgba(255, 255, 255, 0.15);
      color: #fff;
      padding: 6px 10px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
    }
    .custom-text-input {
      background: #0f172a;
      border: 1px solid rgba(255, 255, 255, 0.15);
      color: #fff;
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 12px;
      flex: 1;
      min-width: 80px;
    }
    .btn-apply-custom {
      background: rgba(56, 189, 248, 0.18);
      border: 1px solid rgba(56, 189, 248, 0.4);
      color: #38bdf8;
      padding: 6px 14px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      transition: all 0.2s;
    }
    .btn-apply-custom:hover {
      background: #0284c7;
      color: #fff;
      transform: translateY(-1px);
    }

    .specs-card {
      background: rgba(17, 24, 39, 0.95);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 22px;
    }
    .specs-header {
      font-size: 14px;
      font-weight: 700;
      color: var(--text-muted);
      text-transform: uppercase;
      margin-bottom: 14px;
    }
    .specs-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    .spec-item {
      background: #090e17;
      border: 1px solid rgba(255, 255, 255, 0.06);
      border-radius: 8px;
      padding: 10px 12px;
    }
    .spec-k { font-size: 11px; font-weight: 600; color: var(--text-dim); text-transform: uppercase; }
    .spec-v { font-size: 14px; font-weight: 700; color: #fff; margin-top: 2px; }

    details.tech-inspector {
      background: rgba(17, 24, 39, 0.95);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 16px 20px;
    }
    details.tech-inspector summary {
      font-size: 13px;
      font-weight: 700;
      color: var(--text-muted);
      cursor: pointer;
      outline: none;
    }
    .json-code {
      margin-top: 12px;
      background: #06090e;
      border: 1px solid rgba(255, 255, 255, 0.06);
      border-radius: 8px;
      padding: 12px;
      font-family: 'JetBrains Mono', monospace;
      font-size: 12px;
      color: #7dd3fc;
      max-height: 200px;
      overflow-y: auto;
      white-space: pre-wrap;
    }
  </style>
</head>
<body>
  <div class="container">
    
    <!-- Header -->
    <header>
      <div class="brand-wrap">
        <div class="ebay-logo"><span class="e">e</span><span class="b">b</span><span class="a">a</span><span class="y">y</span></div>
        <div class="brand-meta">
          <h1>Autonomous Shopping Assistant • Mission Control</h1>
          <p>Dual-Engine Physical Mobile Execution • Live eBay Browse API • Live Device Screen &amp; Logs</p>
        </div>
      </div>
      <div class="header-actions">
        <button class="btn-apk" onclick="togglePairingModal()" style="cursor:pointer; background:rgba(37,99,235,0.18); border-color:rgba(56,189,248,0.4); color:#7dd3fc;">
          <span>📡 Mobile Pairing &amp; Dynamic IP</span>
        </button>
        <a href="/download-apk" class="btn-apk">
          <span>📲 Download Mobile APK</span>
        </a>
        <div class="live-status-pill" id="deviceStatusPill">
          <span class="pulse-dot"></span>
          <span id="connLabel">Searching for Device...</span>
        </div>
      </div>
    </header>

    <!-- Dynamic Mobile Pairing Modal -->
    <div id="pairingModal" style="display:none; background:#0f172a; border:1px solid rgba(56,189,248,0.3); border-radius:16px; padding:20px; box-shadow:0 12px 32px rgba(0,0,0,0.5); margin-bottom:10px;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px;">
        <h3 style="font-size:16px; font-weight:700; color:#fff; display:flex; align-items:center; gap:8px;">
          <span>📱 Dynamic Mobile Connection &amp; Zero-Config Guide</span>
        </h3>
        <button onclick="togglePairingModal()" style="background:transparent; border:none; color:#94a3b8; font-size:18px; cursor:pointer;">✕</button>
      </div>
      <p style="font-size:13px; color:#94a3b8; margin-bottom:14px;">
        Zero hardcoded IPs! Network IPs change automatically across Wi-Fi routers. Connect your phone using either method below:
      </p>
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:14px;">
        <!-- Option 1: Wi-Fi Dynamic IP -->
        <div style="background:#090e17; border:1px solid rgba(255,255,255,0.08); border-radius:10px; padding:14px;">
          <div style="font-size:12px; font-weight:700; color:#38bdf8; text-transform:uppercase; margin-bottom:6px;">Option A: Wi-Fi Connection (Same Network)</div>
          <div style="font-size:12px; color:#94a3b8; margin-bottom:8px;">Active PC IP: <strong id="pairPcIp" style="color:#fff;">Detecting...</strong></div>
          <div style="display:flex; gap:6px;">
            <input type="text" id="pairWifiUrl" readonly style="flex:1; background:#04070d; border:1px solid rgba(255,255,255,0.1); border-radius:6px; padding:6px 10px; color:#a5f3fc; font-family:'JetBrains Mono',monospace; font-size:12px;">
            <button onclick="copyField('pairWifiUrl')" style="background:#2563eb; color:#fff; border:none; border-radius:6px; padding:6px 12px; font-size:12px; font-weight:600; cursor:pointer;">Copy</button>
          </div>
        </div>
        <!-- Option 2: USB ADB (Universal Localhost) -->
        <div style="background:#090e17; border:1px solid rgba(255,255,255,0.08); border-radius:10px; padding:14px;">
          <div style="font-size:12px; font-weight:700; color:#34d399; text-transform:uppercase; margin-bottom:6px;">Option B: USB Cable via ADB Reverse (Zero-Config)</div>
          <div style="font-size:12px; color:#94a3b8; margin-bottom:8px;">Run this command in terminal (works on any network):</div>
          <div style="display:flex; gap:6px; margin-bottom:6px;">
            <input type="text" id="pairAdbCmd" readonly value="adb reverse tcp:8000 tcp:8000" style="flex:1; background:#04070d; border:1px solid rgba(255,255,255,0.1); border-radius:6px; padding:6px 10px; color:#a7f3d0; font-family:'JetBrains Mono',monospace; font-size:12px;">
            <button onclick="copyField('pairAdbCmd')" style="background:#059669; color:#fff; border:none; border-radius:6px; padding:6px 12px; font-size:12px; font-weight:600; cursor:pointer;">Copy</button>
          </div>
          <div style="font-size:11px; color:#64748b;">Phone URL will be: <code style="color:#34d399;">ws://127.0.0.1:8000/ws</code> (tap USB button in app)</div>
        </div>
      </div>
      <!-- Auth Token Row -->
      <div style="margin-top:14px; background:#090e17; border:1px solid rgba(255,255,255,0.08); border-radius:10px; padding:12px 14px; display:flex; justify-content:space-between; align-items:center;">
        <div>
          <span style="font-size:12px; color:#94a3b8; font-weight:600;">Security Auth Token:</span>
          <code id="pairToken" style="margin-left:8px; color:#facc15; font-family:'JetBrains Mono',monospace; font-size:13px; font-weight:700;">Loading...</code>
        </div>
        <button onclick="copyToken()" style="background:rgba(250,204,21,0.15); color:#facc15; border:1px solid rgba(250,204,21,0.3); border-radius:6px; padding:5px 12px; font-size:12px; font-weight:600; cursor:pointer;">Copy Token</button>
      </div>
    </div>

    <!-- Search Hero -->
    <div class="search-hero">
      <div class="input-label">
        <span>🎤 Shopping Instruction Input (Web or Phone Voice Orb)</span>
        <span style="font-size: 12px; color: var(--text-dim);">Actions dispatch directly to phone &amp; open official eBay app</span>
      </div>
      <div class="search-bar-row">
        <input 
          type="text" 
          id="queryInput" 
          class="main-input" 
          placeholder="e.g. Find me a ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition" 
          value="ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition"
        />
        <button class="btn-run" id="runBtn" onclick="runSearch()">
          <span>Execute Pipeline</span> <span>➔</span>
        </button>
      </div>
      <div class="chips-row">
        <span class="chips-title">Quick Try:</span>
        <span class="quick-chip" onclick="setQuery('Find Lenovo ThinkPad T14 Gen 2 under $300 with 16GB RAM and 512GB SSD in refurbished condition')">💻 ThinkPad T14 ($300)</span>
        <span class="quick-chip" onclick="setQuery('Find iPhone 13 Pro under $550 in excellent condition')">📱 iPhone 13 Pro ($550)</span>
        <span class="quick-chip" onclick="setQuery('Find Sony WH-1000XM5 wireless headphones under $250')">🎧 Sony WH-1000XM5</span>
        <span class="quick-chip" onclick="setQuery('Find Nike Air Jordan shoes under $150 in new condition')">👟 Nike Shoes ($150)</span>
        <span class="quick-chip" style="border-color: rgba(139, 92, 246, 0.4); color: #c084fc;" onclick="setQuery('cheaper one')">🏷️ 'cheaper one'</span>
        <span class="quick-chip" style="border-color: rgba(139, 92, 246, 0.4); color: #c084fc;" onclick="setQuery('rated wise')">⭐ 'rated wise'</span>
        <span class="quick-chip" style="border-color: rgba(139, 92, 246, 0.4); color: #c084fc;" onclick="setQuery('I want the first one')">👉 'I want the first one'</span>
        <span class="quick-chip" style="border-color: rgba(139, 92, 246, 0.4); color: #c084fc;" onclick="setQuery('I want the second one')">👉 'I want the second one'</span>
        <span class="quick-chip" style="border-color: rgba(56, 189, 248, 0.4); color: #38bdf8;" onclick="setQuery('Set quantity to 2')">🔢 'Set quantity to 2'</span>
        <span class="quick-chip" style="border-color: rgba(249, 115, 22, 0.4); color: #fb923c;" onclick="setQuery('Buy now with quantity 2')">⚡ 'Buy now with quantity 2'</span>
        <span class="quick-chip" style="border-color: rgba(16, 185, 129, 0.4); color: #34d399;" onclick="setQuery('Add to cart')">🛒 'Add to cart'</span>
        <span class="quick-chip" style="border-color: rgba(139, 92, 246, 0.4); color: #a78bfa;" onclick="setQuery('Make an offer')">🤝 'Make an offer'</span>
        <span class="quick-chip" style="border-color: rgba(56, 189, 248, 0.4); color: #38bdf8;" onclick="setQuery('Proceed with OK')">✅ 'Proceed with OK'</span>
        <span class="quick-chip" style="border-color: rgba(56, 189, 248, 0.4); color: #38bdf8;" onclick="setQuery('View my shopping cart')">📦 'View shopping cart'</span>
        <span class="quick-chip" style="border-color: rgba(239, 68, 68, 0.4); color: #f87171;" onclick="setQuery('Add to Watchlist')">❤️ 'Add to Watchlist'</span>
        <span class="quick-chip" style="border-color: rgba(239, 68, 68, 0.4); color: #f87171;" onclick="setQuery('Show my Watchlist')">📋 'Show my Watchlist'</span>
      </div>
    </div>

    <!-- 1-Click Local/Staging Buyer Sign-In Bar (sets 7-day HttpOnly cookie, zero DevTools needed) -->
    <div id="authLoginBar" style="background: rgba(15, 23, 42, 0.9); border: 1px solid rgba(56, 189, 248, 0.35); border-radius: 14px; padding: 12px 16px; margin-bottom: 14px; display: flex; flex-wrap: wrap; align-items: center; gap: 10px; justify-content: space-between;">
      <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
        <span style="font-weight:700; color:#38bdf8;">🔐 Buyer Session (7-Day)</span>
        <input id="loginBuyerId" type="text" value="mobile_staging_buyer" style="background:#0f172a; color:#f8fafc; border:1px solid #334155; border-radius:8px; padding:6px 10px; font-size:13px; width:190px;" />
        <button onclick="quickBuyerLogin()" style="background:#0284c7; color:#fff; border:none; border-radius:8px; padding:7px 14px; font-weight:700; cursor:pointer;">1-Click Sign In</button>
        <button id="copyMobileTokBtn" onclick="copyMobileToken()" style="display:none; background:#10b981; color:#052e16; border:none; border-radius:8px; padding:7px 12px; font-weight:700; cursor:pointer;">📋 Copy 7-Day Mobile Token</button>
      </div>
      <span id="authStatusText" style="font-size:12px; color:#94a3b8;">Click '1-Click Sign In' once to pair Dashboard & Phone for 7 days.</span>
    </div>
    <script>
      window._lastMobileToken = localStorage.getItem('artemis_mobile_token') || '';
      if (window._lastMobileToken) {
        const b = document.getElementById('copyMobileTokBtn');
        if (b) b.style.display = 'inline-block';
      }
      async function quickBuyerLogin() {
        const uid = (document.getElementById('loginBuyerId').value || 'mobile_staging_buyer').trim();
        const st = document.getElementById('authStatusText');
        try {
          const r = await fetch('/api/auth/dev-login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ user_id: uid }),
            credentials: 'same-origin'
          });
          const data = await r.json();
          if (r.ok && data.token) {
            window._lastMobileToken = data.token;
            localStorage.setItem('artemis_mobile_token', data.token);
            if (st) st.textContent = 'Signed in as ' + data.user_id + ' (valid 7 days). Reloading...';
            setTimeout(() => location.reload(), 400);
          } else {
            if (st) st.textContent = 'Login failed: ' + (data.error || r.status);
          }
        } catch (e) {
          if (st) st.textContent = 'Login error: ' + e;
        }
      }
      function copyMobileToken() {
        if (!window._lastMobileToken) return;
        navigator.clipboard.writeText(window._lastMobileToken);
        const st = document.getElementById('authStatusText');
        if (st) st.textContent = '7-day Mobile Token copied! Paste once in Android app Token box.';
      }
    </script>

    <!-- 7-Stage Pipeline Stepper -->
    <div class="pipeline-card">
      <div class="pipeline-stepper">
        <div class="pipe-node active" id="stageNode1"><div class="pipe-step-tag">STAGE 1</div><div class="pipe-step-title">Prompt Ingest</div></div>
        <div class="pipe-node active" id="stageNode2"><div class="pipe-step-tag">STAGE 2</div><div class="pipe-step-title">Constraint Parser</div></div>
        <div class="pipe-node active" id="stageNode3"><div class="pipe-step-tag">STAGE 3</div><div class="pipe-step-title">Aspect Compiler</div></div>
        <div class="pipe-node active" id="stageNode4"><div class="pipe-step-tag">STAGE 4</div><div class="pipe-step-title">eBay Browse API</div></div>
        <div class="pipe-node active" id="stageNode5"><div class="pipe-step-tag">STAGE 5</div><div class="pipe-step-title">Local Validator</div></div>
        <div class="pipe-node active" id="stageNode6"><div class="pipe-step-tag">STAGE 6</div><div class="pipe-step-title">Decision Ranker</div></div>
        <div class="pipe-node active" id="stageNode7"><div class="pipe-step-tag">STAGE 7</div><div class="pipe-step-title">Mobile Execution</div></div>
      </div>
    </div>

    <!-- PRIMARY 3-COLUMN WORKSPACE: Screen Mirror (Left) | Candidates (Center) | Concierge (Right) -->
    <div class="workspace-grid">
      
      <!-- Column 1: Live Mobile Screen Mirror (Enlarged) -->
      <div class="device-mirror-card">
        <div class="mirror-header">
          <div class="mirror-title">
            <span>📱 Live Mobile Screen</span>
          </div>
          <span class="phone-badge" id="phoneModelBadge">Detecting Device...</span>
        </div>
        
        <div class="phone-chassis">
          <div class="phone-notch"></div>
          <img id="deviceScreenImg" class="phone-screen-img" style="display: none;" alt="Live Screen Mirror" />
          <div id="screenPlaceholder" class="phone-placeholder">
            <svg fill="none" stroke="currentColor" stroke-width="1.5" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M10.5 1.5H8.25A2.25 2.25 0 006 3.75v16.5a2.25 2.25 0 002.25 2.25h7.5A2.25 2.25 0 0018 20.25V3.75a2.25 2.25 0 00-2.25-2.25H13.5m-3 0V3h3V1.5m-3 0h3m-3 18.75h3"/>
            </svg>
            <p>Live Device Mirror</p>
            <span>Connected phone screen will mirror here in real-time</span>
          </div>
        </div>

        <div class="mirror-controls">
          <button class="btn-ctrl" style="border-color: rgba(234, 88, 12, 0.6); color: #fb923c; font-weight: 800;" onclick="openEbayApp()">🚀 Open eBay App</button>
          <button class="btn-ctrl" onclick="refreshScreen()">📸 Refresh Screen</button>
          <button class="btn-ctrl" onclick="testVoice()">🔊 Test Speaker</button>
          <button class="btn-ctrl" style="border-color: rgba(56, 189, 248, 0.4); color: #38bdf8;" onclick="tapItemOnScreen(1)">👆 Tap #1 on Phone</button>
          <button class="btn-ctrl" style="border-color: rgba(16, 185, 129, 0.4); color: #10b981;" onclick="tapItemOnScreen(2)">👆 Tap #2 on Phone</button>
        </div>
      </div>

      <!-- Right Column: Mobile-First AI Shopper (Phone-Grounded) -->
      <div class="concierge-column">
        
        <!-- Speech Card -->
        <div class="speech-bubble-card">
          <div class="bubble-header">
            <span>🗣️ Personal Shopper Voice Recommendation</span>
          <span class="badge" style="background: rgba(16, 185, 129, 0.15); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.3);">Screen observation available</span>
          </div>
          <div class="speech-box" id="speechBox">
            Executing search pipeline...
          </div>
          <div id="conversationalChipsBox" style="display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px;"></div>
        </div>

        <!-- Live Items Detected on Mobile Screen -->
        <div class="screen-items-card">
          <div class="screen-items-header">
            <span>📱 Items Detected on Mobile Screen</span>
            <span class="badge" id="screenVerifyBadge" style="background: rgba(148, 163, 184, 0.15); color: #94a3b8; border: 1px solid rgba(148, 163, 184, 0.3);">Awaiting Device</span>
          </div>
          <div id="screenItemsList" class="screen-items-container">
            <div style="color: var(--text-muted); padding: 25px; text-align: center; font-size: 13px;">
              Awaiting search to extract live items and exact prices from phone screen...
            </div>
          </div>
        </div>

        <!-- Direct Shopping & Mobile Execution Control Center -->
        <div class="direct-actions-card">
          <div class="direct-actions-header">
            <span>⚡ Direct Phone Actions</span>
            <span class="phone-badge" style="background: rgba(56, 189, 248, 0.15); color: #38bdf8;">1-Click Physical Sync</span>
          </div>

          <!-- Purchase Action Buttons -->
          <div class="action-btn-row">
            <button class="btn-action-primary" onclick="directBuyItNow()">
              <span>⚡ Buy Now / Buying Options</span>
            </button>
            <button class="btn-action-secondary" onclick="directAddToCart()">
              <span>🛒 Add to Cart</span>
            </button>
            <button class="btn-action-tertiary" onclick="directMakeOffer()">
              <span>🤝 Make Offer</span>
            </button>
            <button class="btn-action-outline" onclick="directAddToWatchlist()">
              <span>❤️ Watchlist</span>
            </button>
          </div>

          <!-- Direct Quantity Controls -->
          <div class="control-sub-row">
            <span class="control-sub-label">Quantity:</span>
            <div class="qty-stepper">
              <button class="qty-step-btn" onclick="stepQuantity(-1)">−</button>
              <span class="qty-val-display" id="directQtyDisplay">1</span>
              <button class="qty-step-btn" onclick="stepQuantity(1)">+</button>
            </div>
            <div style="display: flex; gap: 6px; flex-wrap: wrap;">
              <span class="action-chip" onclick="directSetQuantity(1)">1</span>
              <span class="action-chip" onclick="directSetQuantity(2)">2</span>
              <span class="action-chip" onclick="directSetQuantity(3)">3</span>
              <span class="action-chip" onclick="directSetQuantity(4)">4</span>
              <span class="action-chip" onclick="directSetQuantity(5)">5</span>
            </div>
          </div>

          <!-- Dynamic Context-Aware Variants (Populated per active product) -->
          <div class="control-sub-row" id="variantsControlRow">
            <span class="control-sub-label">Variants:</span>
            <div id="variantsStatusArea" style="display: flex; align-items: center; gap: 8px; flex: 1; flex-wrap: wrap;">
              <span id="variantsStatusText" style="color: #94a3b8; font-size: 12px; font-weight: 500;">
                <span style="color: #10b981; font-weight: 600;">✓ Single-specification listing</span> (No variant selection required)
              </span>
              <div id="dynamicVariantChips" style="display: none; gap: 6px; flex-wrap: wrap;"></div>
            </div>
          </div>

          <!-- Screen Option Tap Tool -->
          <div class="control-sub-row">
            <span class="control-sub-label">Custom:</span>
            <div class="custom-input-group">
              <select id="customVarType" class="custom-select">
                <option value="Option">Option</option>
                <option value="Size">Size</option>
                <option value="Color">Color</option>
                <option value="Style">Style</option>
                <option value="Spec">Spec</option>
              </select>
              <input id="customVarVal" class="custom-text-input" placeholder="Type visible option name (e.g. 10, Black, Red)" />
              <button class="btn-apply-custom" onclick="applyCustomVariant()">Tap on Phone</button>
            </div>
          </div>
        </div>

        <!-- Specs Breakdown -->
        <div class="specs-card">
          <div class="specs-header">Resolved Target Specifications</div>
          <div class="specs-grid" id="specsGrid">
            <div class="spec-item"><div class="spec-k">Category</div><div class="spec-v" id="specCat">Loading...</div></div>
            <div class="spec-item"><div class="spec-k">Price Ceiling</div><div class="spec-v" id="specPrice">Loading...</div></div>
            <div class="spec-item"><div class="spec-k">Target RAM</div><div class="spec-v" id="specRam">Loading...</div></div>
            <div class="spec-item"><div class="spec-k">Target Storage</div><div class="spec-v" id="specStorage">Loading...</div></div>
          </div>
        </div>

        <!-- Constraint Lifecycle Audit Scorecard -->
        <div class="specs-card">
          <div class="specs-header" style="display: flex; justify-content: space-between; align-items: center;">
            <span>🛡️ Constraint Lifecycle Audit Scorecard</span>
            <span id="auditSummaryBadge" class="badge" style="background: rgba(16, 185, 129, 0.15); color: #10b981;">0 Verified</span>
          </div>
          <div id="constraintAuditList" style="display: flex; flex-direction: column; gap: 8px; margin-top: 10px;">
            <div style="color: var(--text-muted); font-size: 12px; text-align: center; padding: 12px;">
              Awaiting query constraints to audit verification lifecycle...
            </div>
          </div>
        </div>

        <!-- Technical JSON Inspector -->
        <details class="tech-inspector">
          <summary>🔍 Inspect Raw eBay API &amp; Execution Payload</summary>
          <div class="json-code" id="rawJsonBox">{}</div>
        </details>

      </div>

    </div>

    <!-- BOTTOM FULL-WIDTH: Live Agent Execution Terminal Logs -->
    <div class="terminal-card">
      <div class="terminal-header">
        <div class="terminal-title">
          <span>🖥️ Live Agent Execution Stream &amp; Device Traces</span>
        </div>
        <div class="terminal-actions">
          <button class="btn-term" onclick="clearLogs()">Clear</button>
        </div>
      </div>
      <div class="terminal-box" id="terminalBox">
        <!-- Live log rows inserted here -->
      </div>
    </div>

  </div>

  <script>
    let ws = null;
    let gatewayToken = sessionStorage.getItem('gatewayToken');
    if (!gatewayToken || gatewayToken === '__GATEWAY_TOKEN__') {
      gatewayToken = '__GATEWAY_TOKEN__';
      try { sessionStorage.setItem('gatewayToken', gatewayToken); } catch(e) {}
    }
    const gatewayFetch = window.fetch.bind(window);
    window.fetch = async (url, options = {}) => {
      const headers = new Headers(options.headers || {});
      if (gatewayToken && typeof url === 'string' && url.startsWith('/api/')) headers.set('x-auth-token', gatewayToken);
      const response = await gatewayFetch(url, { ...options, headers });
      if (!response.ok) throw new Error(`Request failed (${response.status})`);
      return response;
    };

    // WebSocket connection to Mission Control live stream
    function initWebSocket() {
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const tokenQuery = gatewayToken ? `?token=${encodeURIComponent(gatewayToken)}` : '';
      const wsUrl = `${protocol}//${window.location.host}/ws/dashboard${tokenQuery}`;
      
      ws = new WebSocket(wsUrl);

      ws.onopen = () => {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'SYSTEM',
          message: 'Connected to Artemis Mission Control WebSocket stream'
        });
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          handleWsMessage(msg);
        } catch (e) {
          console.error('WS Parse Error:', e);
        }
      };

      ws.onclose = () => {
        setTimeout(initWebSocket, 2000);
      };
    }

    function handleWsMessage(msg) {
      if (msg.type === 'init') {
        if (msg.device) updateDeviceUI(msg.device);
        if (msg.logs && Array.isArray(msg.logs)) {
          msg.logs.forEach(l => addLogEntry(l));
        }
      } else if (msg.type === 'log') {
        if (msg.entry) {
          addLogEntry(msg.entry);
          activateStageNode(msg.entry.stage);
        }
      } else if (msg.type === 'device_status') {
        updateDeviceUI(msg.connected ? msg.device : null);
      } else if (msg.type === 'screen_frame') {
        updateScreenImage(msg.image);
      } else if (msg.type === 'speech_update') {
        const speechEl = document.getElementById('speechBox');
        if (speechEl && msg.speech) speechEl.innerHTML = formatSpeechMarkdown(msg.speech);
      } else if (msg.type === 'screen_perception_update') {
        renderScreenItems(msg.items, msg.speech, true);
      } else if (msg.type === 'search_result') {
        if (msg.data) renderResults(msg.data);
        setButtonLoading(false);
      }
    }

    function setButtonLoading(loading) {
      const btn = document.getElementById('runBtn');
      if (!btn) return;
      if (loading) {
        btn.disabled = true;
        btn.innerHTML = `<span class="btn-spinner"></span> <span>Executing Pipeline...</span>`;
      } else {
        btn.disabled = false;
        btn.innerHTML = `<span>Execute Pipeline</span> <span>➔</span>`;
      }
    }

    function activateStageNode(stageName) {
      if (!stageName) return;
      const s = stageName.toUpperCase().trim();
      const stageMap = {
        'STAGE 1': 1,
        'STAGE 2': 2,
        'STAGE 3': 3,
        'STAGE 4': 4,
        'STAGE 5': 5,
        'STAGE 6': 6,
        'STAGE 7': 7,
        'MOBILE EXEC': 7,
      };
      const num = stageMap[s];
      if (num) {
        for (let i = 1; i <= 7; i++) {
          const el = document.getElementById(`stageNode${i}`);
          if (el) {
            if (i <= num) el.classList.add('active');
            else el.classList.remove('active');
          }
        }
      }
    }

    window.currentConnectedDevice = null;
    function updateDeviceUI(dev) {
      window.currentConnectedDevice = dev;
      const label = document.getElementById('connLabel');
      const pill = document.getElementById('deviceStatusPill');
      const badge = document.getElementById('phoneModelBadge');

      if (dev && dev.model) {
        label.textContent = `${dev.model} Connected`;
        badge.textContent = `${dev.model} • ${dev.width || ''}x${dev.height || ''}`;
        pill.style.background = 'rgba(16, 185, 129, 0.12)';
        pill.style.color = '#10b981';
      } else {
        label.textContent = 'Phone Disconnected';
        badge.textContent = 'No Device Attached';
        pill.style.background = 'rgba(239, 68, 68, 0.12)';
        pill.style.color = '#ef4444';
      }
    }

    function updateScreenImage(b64Src) {
      const img = document.getElementById('deviceScreenImg');
      const placeholder = document.getElementById('screenPlaceholder');
      if (b64Src) {
        img.src = b64Src;
        img.style.display = 'block';
        placeholder.style.display = 'none';
      }
    }

    function addLogEntry(entry) {
      const box = document.getElementById('terminalBox');
      if (!box) return;

      const row = document.createElement('div');
      row.className = 'log-row';

      let stageClass = 'tag-stage1';
      const st = (entry.stage || '').toUpperCase();
      if (st === 'STAGE 2') stageClass = 'tag-stage2';
      else if (st === 'STAGE 3') stageClass = 'tag-stage3';
      else if (st === 'STAGE 4') stageClass = 'tag-stage4';
      else if (st === 'STAGE 5') stageClass = 'tag-stage5';
      else if (st === 'STAGE 6') stageClass = 'tag-stage6';
      else if (st === 'STAGE 7') stageClass = 'tag-stage7';
      else if (st === 'MOBILE EXEC' || st === 'VOICE IN') stageClass = 'tag-mobile';
      else if (st === 'DEVICE') stageClass = 'tag-device';

      row.innerHTML = `
        <span class="log-ts">[${entry.timestamp || ''}]</span>
        <span class="log-tag ${stageClass}">${entry.stage || 'INFO'}</span>
        <span class="log-msg">${escapeHtml(entry.message || '')}</span>
      `;

      box.appendChild(row);
      box.scrollTop = box.scrollHeight;
    }

    function clearLogs() {
      document.getElementById('terminalBox').innerHTML = '';
    }

    function escapeHtml(text) {
      const div = document.createElement('div');
      div.textContent = text;
      return div.innerHTML;
    }

    function formatSpeechMarkdown(text) {
      if (!text) return '';
      const escaped = escapeHtml(text);
      return escaped.replace(/\*\*(.+?)\*\*/g, '<strong style="color: #38bdf8; font-weight: 700;">$1</strong>');
    }

    function renderConversationalChips(chips) {
      const cont = document.getElementById('conversationalChipsBox');
      if (!cont) return;
      cont.innerHTML = '';
      if (!Array.isArray(chips) || chips.length === 0) return;
      chips.forEach(chip => {
        const btn = document.createElement('span');
        btn.className = 'quick-chip';
        btn.style.borderColor = 'rgba(56, 189, 248, 0.45)';
        btn.style.color = '#38bdf8';
        btn.style.background = 'rgba(56, 189, 248, 0.08)';
        btn.style.fontWeight = '600';
        btn.textContent = `💬 ${chip}`;
        btn.onclick = () => setQuery(chip);
        cont.appendChild(btn);
      });
    }

    async function openEbayApp() {
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: 'Directly opening official eBay app on connected phone...'
        });
        await fetch('/api/device/launch_ebay', { method: 'POST' });
        setTimeout(refreshScreen, 1200);
      } catch (e) {
        console.error(e);
      }
    }

    async function refreshScreen() {
      try {
        await fetch('/api/device/request_screen', { method: 'POST' });
        // Poll screen endpoint progressively (at 600ms, 1500ms, and 3000ms)
        [600, 1500, 3000].forEach(delay => {
          setTimeout(async () => {
            const resp = await fetch('/api/device/screen');
            if (resp.ok) {
              const blob = await resp.blob();
              updateScreenImage(URL.createObjectURL(blob));
            }
          }, delay);
        });
      } catch (e) {
        console.error(e);
      }
    }

    async function testVoice() {
      try {
        await fetch('/api/device/speak', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: "Hello! Autonomous eBay shopping assistant is connected and ready to assist you." })
        });
      } catch (e) {
        console.error(e);
      }
    }

    async function openOnPhone(url, title) {
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: `Manually dispatching item to phone: ${title}`
        });
        await fetch('/api/device/open_item', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url: url, title: title })
        });
      } catch (e) {
        console.error(e);
      }
    }

    let currentSelectedQty = 1;

    async function directBuyItNow() {
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: 'Executing Direct Buy Now / Buying Options on phone...'
        });
        await fetch('/api/device/buy_it_now', { method: 'POST' });
        refreshScreen();
      } catch (e) {
        console.error(e);
      }
    }

    async function directAddToCart() {
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: 'Executing Direct Add to Cart on phone...'
        });
        await fetch('/api/device/add_to_cart', { method: 'POST' });
        refreshScreen();
      } catch (e) {
        console.error(e);
      }
    }

    async function directAddToWatchlist() {
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: 'Executing Direct Add to Watchlist on phone...'
        });
        await fetch('/api/device/add_to_watchlist', { method: 'POST' });
        refreshScreen();
      } catch (e) {
        console.error(e);
      }
    }

    async function directMakeOffer(amount = null) {
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: 'Executing Direct Make Offer on phone...'
        });
        await fetch('/api/device/make_offer', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ offer_amount: amount })
        });
        refreshScreen();
      } catch (e) {
        console.error(e);
      }
    }

    async function directHandleDialog(action = 'ok') {
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: `Executing dialog action '${action}' on phone...`
        });
        await fetch('/api/device/handle_dialog', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: action })
        });
        refreshScreen();
      } catch (e) {
        console.error(e);
      }
    }

    async function directSetQuantity(qty) {
      currentSelectedQty = Math.max(1, parseInt(qty) || 1);
      const disp = document.getElementById('directQtyDisplay');
      if (disp) disp.textContent = currentSelectedQty;
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: `Directly setting quantity to ${currentSelectedQty} on phone...`
        });
        await fetch('/api/device/set_quantity', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ quantity: currentSelectedQty })
        });
        refreshScreen();
      } catch (e) {
        console.error(e);
      }
    }

    function stepQuantity(delta) {
      directSetQuantity(currentSelectedQty + delta);
    }

    async function directSelectVariant(type, val) {
      try {
        addLogEntry({
          timestamp: new Date().toTimeString().split(' ')[0],
          stage: 'MOBILE EXEC',
          message: `Directly selecting variant '${type}=${val}' on phone...`
        });
        await fetch('/api/device/select_variant', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ type: type, value: val })
        });
        refreshScreen();
      } catch (e) {
        console.error(e);
      }
    }

    function applyCustomVariant() {
      const type = document.getElementById('customVarType').value;
      const val = document.getElementById('customVarVal').value.trim();
      if (!val) return;
      directSelectVariant(type, val);
    }

    function setQuery(q) {
      document.getElementById('queryInput').value = q;
      runSearch();
    }

    function appendPill(pill) {
      const input = document.getElementById('queryInput');
      input.value = input.value.trim() + ' with ' + pill;
      runSearch();
    }

    async function runSearch() {
      const q = document.getElementById('queryInput').value.trim();
      if (!q) return;

      setButtonLoading(true);
      activateStageNode('STAGE 1');

      const cont = document.getElementById('screenItemsList');
      if (cont) {
        cont.innerHTML = '<div style="text-align: center; color: var(--text-muted); padding: 40px 0; font-size: 14px;">⚡ Launching eBay on mobile phone & extracting live screen items...</div>';
      }
      const speechBox = document.getElementById('speechBox');
      if (speechBox) {
        speechBox.textContent = 'Launching mobile search & extracting visible deals directly from device screen...';
      }

      try {
        let dashSessionId = sessionStorage.getItem('artemis_session_id');
        if (!dashSessionId) {
          dashSessionId = 'dash-' + Math.random().toString(36).substring(2, 12);
          sessionStorage.setItem('artemis_session_id', dashSessionId);
        }
        const devId = window.currentConnectedDevice ? window.currentConnectedDevice.device_id : undefined;
        const resp = await fetch('/api/search', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            query: q,
            device_id: devId,
            marketplace_id: "EBAY_US"
          })
        });
        const data = await resp.json();
        renderResults(data);
      } catch (err) {
        if (cont) {
          cont.replaceChildren();
          const message = document.createElement('div');
          message.style.cssText = 'color: var(--danger); padding: 25px; text-align: center;';
          message.textContent = `Search Error: ${err}`;
          cont.appendChild(message);
        }
      } finally {
        setButtonLoading(false);
      }
    }

    function renderResults(data) {
      // Auto-refresh the live mobile screen mirror so the user sees the newly opened search!
      if (typeof refreshScreen === 'function') {
        refreshScreen();
      }

      if (data.speech_response) {
        const speechEl = document.getElementById('speechBox');
        if (speechEl) speechEl.innerHTML = formatSpeechMarkdown(data.speech_response);
      }
      renderConversationalChips(data.suggested_chips || (data.constraints && data.constraints.suggested_chips) || []);
      if (data.screen_items && data.screen_items.length) {
        renderScreenItems(data.screen_items, data.speech_response, true);
      } else if (data.candidates && data.candidates.length) {
        renderScreenItems(data.candidates, data.speech_response, false);
      } else if (data.items && data.items.length) {
        renderScreenItems(data.items, data.speech_response, false);
      } else if (data.item) {
        renderScreenItems([data.item], data.speech_response, false);
      } else if (data.top_item) {
        renderScreenItems([data.top_item], data.speech_response, false);
      } else if (data.action === 'interview' || data.status === 'awaiting_interview_response' || data.consultation_mode === 'CATEGORY_INTERVIEW') {
        const cont = document.getElementById('screenItemsList');
        const badge = document.getElementById('screenVerifyBadge');
        if (badge) {
          badge.textContent = 'Interview In Progress';
          badge.style.background = 'rgba(56, 189, 248, 0.15)';
          badge.style.color = '#38bdf8';
          badge.style.border = '1px solid rgba(56, 189, 248, 0.3)';
        }
        if (cont) {
          cont.innerHTML = `
            <div style="color: var(--text-muted); padding: 35px 20px; text-align: center; font-size: 13px;">
              <div style="font-size: 26px; margin-bottom: 8px;">💬</div>
              <div style="font-weight: 600; color: #f1f5f9; font-size: 14px; margin-bottom: 6px;">Clarifying Preferences</div>
              <div style="max-width: 380px; margin: 0 auto; line-height: 1.5;">Please answer the question above to refine your search before listings are retrieved.</div>
            </div>
          `;
        }
      }
      const rawBox = document.getElementById('rawJsonBox');
      if (rawBox) rawBox.textContent = JSON.stringify(data, null, 2);

      // Update specs grid
      const constraints = data.constraints || {};
      const aspects = constraints.aspect_filters || {};
      const elCat = document.getElementById('specCat');
      if (elCat) elCat.textContent = constraints.category_id ? `Category ${constraints.category_id}` : 'All Categories';
      const elPrice = document.getElementById('specPrice');
      if (elPrice) elPrice.textContent = constraints.price_max ? `$${constraints.price_max}` : 'No Ceiling';
      const elRam = document.getElementById('specRam');
      if (elRam) {
        const ramVal = aspects['RAM Size'] || aspects['RAM'];
        elRam.textContent = ramVal ? (Array.isArray(ramVal) ? ramVal.join(', ') : String(ramVal)) : 'Any';
      }
      const elStorage = document.getElementById('specStorage');
      if (elStorage) {
        const storVal = aspects['SSD Capacity'] || aspects['Storage'] || aspects['Hard Drive Capacity'];
        elStorage.textContent = storVal ? (Array.isArray(storVal) ? storVal.join(', ') : String(storVal)) : 'Any';
      }

      // Render constraint audit scorecard
      const auditCont = document.getElementById('constraintAuditList');
      const auditBadge = document.getElementById('auditSummaryBadge');
      const report = data.constraint_report || (data.constraints && data.constraints.constraint_report) || [];
      if (auditCont) {
        if (report.length > 0) {
          const verifiedCount = report.filter(r => r.status === 'Verified' || r.status === 'Applied').length;
          if (auditBadge) auditBadge.textContent = `${verifiedCount}/${report.length} Reported applied`;
          auditCont.innerHTML = report.map(r => {
            let color = '#38bdf8';
            let bg = 'rgba(56, 189, 248, 0.12)';
            if (r.status === 'Verified') { color = '#10b981'; bg = 'rgba(16, 185, 129, 0.12)'; }
            else if (r.status === 'Unsupported') { color = '#f59e0b'; bg = 'rgba(245, 158, 11, 0.12)'; }
            return `
              <div style="display: flex; align-items: center; justify-content: space-between; background: #090e17; border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 8px; padding: 8px 12px; font-size: 12px;">
                <div style="display: flex; flex-direction: column; gap: 2px;">
                  <span style="font-weight: 700; color: #fff; text-transform: capitalize;">${escapeHtml(r.constraint)} (${escapeHtml(r.filter_family)})</span>
                  <span style="color: var(--text-muted); font-size: 11px;">${escapeHtml(r.details || r.value)}</span>
                </div>
                <span style="background: ${bg}; color: ${color}; font-weight: 700; padding: 3px 8px; border-radius: 6px; font-size: 11px;">${escapeHtml(r.status)}</span>
              </div>
            `;
          }).join('');
        } else {
          auditCont.innerHTML = '<div style="color: var(--text-muted); font-size: 12px; text-align: center; padding: 12px;">No active constraints on current query.</div>';
        }
      }

      // Dynamically update variants panel based on actual listing specifications
      updateDynamicVariants(data);
    }

    function updateDynamicVariants(data) {
      const statusText = document.getElementById('variantsStatusText');
      const chipsCont = document.getElementById('dynamicVariantChips');
      if (!statusText || !chipsCont) return;

      chipsCont.innerHTML = '';
      const item = data.top_item || data.item;
      const pills = data.aspect_pills || [];
      const constraints = data.constraints || {};
      const aspects = constraints.aspect_filters || {};

      // Detect if there are actionable multi-variant attributes (e.g. Size, Color, Style)
      const variantOptions = [];

      // Check aspect filters for variant keys
      for (const [k, v] of Object.entries(aspects)) {
        if (/size|color|colour|style|pattern/i.test(k)) {
          const vals = Array.isArray(v) ? v : [v];
          vals.forEach(val => variantOptions.push({ type: k, value: String(val) }));
        }
      }

      // Check aspect pills for specific size/color options
      pills.forEach(p => {
        if (typeof p === 'string' && /size|black|white|blue|red|silver|grey|gold|green/i.test(p)) {
          variantOptions.push({ type: 'Option', value: p });
        }
      });

      if (variantOptions.length > 0) {
        statusText.style.display = 'none';
        chipsCont.style.display = 'flex';
        variantOptions.slice(0, 6).forEach(opt => {
          const span = document.createElement('span');
          span.className = 'action-chip';
          span.textContent = `${opt.type !== 'Option' ? opt.type + ': ' : ''}${opt.value}`;
          span.onclick = () => directSelectVariant(opt.type, opt.value);
          chipsCont.appendChild(span);
        });
      } else {
        // Standard listing with single spec (laptops, coins, fixed items)
        chipsCont.style.display = 'none';
        statusText.style.display = 'inline';
        statusText.innerHTML = '<span style="color: #10b981; font-weight: 600;">✓ Single-specification listing</span> <span style="color: #64748b; font-size: 11px;">(Ready for 1-Click Buy / Cart)</span>';
      }
    }

    async function selectItemByIndex(idx) {
      const ords = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];
      const term = idx <= 10 ? `I want the ${ords[idx-1]} one` : `Open item #${idx}`;
      document.getElementById('queryInput').value = term;
      await runSearch();
    }

    function renderScreenItems(items, speech, isPhoneScreen = true) {
      if (speech) {
        const speechEl = document.getElementById('speechBox');
        if (speechEl) speechEl.textContent = speech;
      }
      const listEl = document.getElementById('screenItemsList');
      if (!listEl) return;

      const badgeEl = document.getElementById('screenVerifyBadge');
      if (badgeEl) {
        if (isPhoneScreen && items && items.length > 0) {
          badgeEl.textContent = 'Phone screen items observed; listing details unverified';
          badgeEl.style.background = 'rgba(16, 185, 129, 0.15)';
          badgeEl.style.color = '#10b981';
          badgeEl.style.borderColor = 'rgba(16, 185, 129, 0.3)';
        } else if (!isPhoneScreen && items && items.length > 0) {
          badgeEl.textContent = '🌐 Catalog Candidates (Syncing Phone...)';
          badgeEl.style.background = 'rgba(59, 130, 246, 0.15)';
          badgeEl.style.color = '#60a5fa';
          badgeEl.style.borderColor = 'rgba(59, 130, 246, 0.3)';
        } else {
          badgeEl.textContent = 'No phone items available; observation status unknown';
          badgeEl.style.background = 'rgba(245, 158, 11, 0.15)';
          badgeEl.style.color = '#f59e0b';
          badgeEl.style.borderColor = 'rgba(245, 158, 11, 0.3)';
        }
      }

      if (!items || !items.length) {
        listEl.replaceChildren();
        const empty = document.createElement('div');
        empty.style.cssText = 'color: #f59e0b; padding: 25px; text-align: center; font-size: 13px;';
        empty.textContent = 'No phone items available. Check the observation status before changing filters.';
        listEl.appendChild(empty);
        return;
      }
      listEl.replaceChildren();
      items.forEach((it, idx) => {
        const priceStr = (typeof it.price === 'object' && it.price !== null)
          ? (it.price.value != null ? `${it.price.value} ${it.price.currency || it.price.currencyCode || ''}`.trim() : (it.price.text || ''))
          : (it.price ? String(it.price) : '');
        const titleStr = (it.title && String(it.title).trim() !== '' && String(it.title).toLowerCase() !== 'null' && String(it.title).toLowerCase() !== 'undefined')
          ? it.title
          : (it.brand ? `${it.brand} ${it.model || ''}`.trim() : (it.name || 'Untitled listing'));
        const row = document.createElement('div');
        row.className = 'screen-item-row';
        const label = document.createElement('span');
        label.className = 'screen-item-idx';
        label.textContent = `#${idx + 1}`;
        const details = document.createElement('div');
        details.className = 'screen-item-details';
        const title = document.createElement('div');
        title.className = 'screen-item-title';
        title.textContent = titleStr;
        const meta = document.createElement('div');
        meta.className = 'screen-item-meta';
        for (const [value, className, prefix] of [
          [it.condition, 'badge badge-cond', ''],
          [it.rating, '', '⭐ '],
          [it.shipping, '', '📦 '],
        ]) {
          if (value == null || value === '') continue;
          const span = document.createElement('span');
          span.className = className;
          span.textContent = prefix + String(value);
          meta.appendChild(span);
        }
        details.append(title, meta);
        const controls = document.createElement('div');
        controls.style.cssText = 'display: flex; flex-direction: column; align-items: flex-end; gap: 6px;';
        const price = document.createElement('div');
        price.className = 'screen-item-price';
        price.textContent = priceStr;
        const button = document.createElement('button');
        button.className = 'btn-tap-item';
        button.textContent = 'Tap on Phone';
        button.addEventListener('click', () => tapItemOnScreen(idx + 1));
        controls.append(price, button);
        row.append(label, details, controls);
        listEl.appendChild(row);
      });
    }

    async function tapItemOnScreen(idx) {
      try {
        const resp = await fetch('/api/device/tap_item', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ index: idx })
        });
        const res = await resp.json();
        console.log('Tapped item:', res);
        setTimeout(refreshScreen, 1200);
        setTimeout(refreshScreen, 2500);
      } catch (e) {
        console.error(e);
      }
    }

    function togglePairingModal() {
      const modal = document.getElementById('pairingModal');
      modal.style.display = modal.style.display === 'none' ? 'block' : 'none';
      if (modal.style.display === 'block') {
        fetchConnectionInfo();
      }
    }

    async function fetchConnectionInfo() {
      try {
        const res = await fetch('/api/connection_info');
        if (res.ok) {
          const data = await res.json();
          document.getElementById('pairPcIp').innerText = data.primary_ip || '127.0.0.1';
          document.getElementById('pairWifiUrl').value = data.wifi_ws_url;
          document.getElementById('pairAdbCmd').value = data.adb_reverse_cmd;
          document.getElementById('pairToken').innerText = data.auth_token || gatewayToken || 'artemis_secure_token_2026';
        }
      } catch (e) {
        console.error('Error fetching connection info:', e);
      }
    }

    function copyField(elementId) {
      const el = document.getElementById(elementId);
      navigator.clipboard.writeText(el.value);
      alert('Copied: ' + el.value);
    }

    function copyToken() {
      const token = document.getElementById('pairToken').innerText;
      navigator.clipboard.writeText(token);
      alert('Copied Auth Token: ' + token);
    }

    window.addEventListener('load', () => {
      initWebSocket();
      refreshScreen();
    });
  </script>
</body>
</html>
"""
