"""High-craft Operate-mode web dashboard, Meta compliance legal pages, OAuth callback, and SVG assets."""

import html
import json

import config

MANIFEST = json.dumps({
    "name": "SR KING IG DM",
    "short_name": "SR KING",
    "start_url": "/",
    "display": "browser",
    "background_color": "#0D0D0F",
    "theme_color": "#0D0D0F",
    "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}],
})

ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
    '<rect width="512" height="512" rx="48" fill="#0D0D0F"/>'
    '<rect x="36" y="36" width="440" height="440" rx="32" fill="#D9385A"/>'
    '<text x="256" y="322" font-size="192" font-family="system-ui,-apple-system,sans-serif" '
    'font-weight="800" letter-spacing="-8" text-anchor="middle" fill="#F2EFE9">SR</text>'
    '</svg>'
)

SVG_CHECK = (
    '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#22C55E" '
    'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<polyline points="20 6 9 17 4 12"/></svg>'
)
SVG_CROSS = (
    '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#EF4444" '
    'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>'
)
SVG_CLOCK = (
    '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#F59E0B" '
    'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>'
)


def render_legal_page(title: str, subtitle: str, body_html: str) -> str:
    safe_title = html.escape(title)
    safe_sub = html.escape(subtitle)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title} | SR KING IG Automation</title>
  <link rel="icon" href="/icon.svg" type="image/svg+xml" />
  <style>
    :root {{ --bg:#0D0D0F; --card:#141418; --border:rgba(242,239,233,.11); --ink:#F2EFE9; --muted:#A09F9B; --accent:#D9385A; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; background:var(--bg); color:var(--ink); font-family:'Plus Jakarta Sans',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; line-height:1.65; }}
    .wrap {{ max-width:780px; margin:0 auto; padding:32px 20px 64px; }}
    .top {{ display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:24px; padding-bottom:16px; border-bottom:1px solid var(--border); }}
    .brand {{ font-weight:800; letter-spacing:.01em; color:var(--ink); text-decoration:none; display:inline-flex; align-items:center; gap:10px; }}
    .badge {{ width:28px; height:28px; border-radius:4px; background:var(--accent); display:inline-flex; align-items:center; justify-content:center; font-size:.78rem; font-weight:800; color:#F2EFE9; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:6px; padding:28px; }}
    h1 {{ margin:0 0 6px; font-size:1.55rem; letter-spacing:-.02em; }}
    h2 {{ margin:24px 0 8px; font-size:1.05rem; color:var(--ink); }}
    p, li {{ color:var(--muted); font-size:.94rem; }}
    ul, ol {{ padding-left:20px; }}
    a {{ color:#F4728D; }}
    .sub {{ color:var(--muted); font-size:.85rem; margin-bottom:20px; }}
    code {{ background:rgba(242,239,233,.07); padding:2px 6px; border-radius:4px; color:var(--ink); font-size:.84rem; font-family:ui-monospace,SFMono-Regular,Menlo,monospace; }}
    .foot {{ margin-top:24px; display:flex; flex-wrap:wrap; gap:16px; font-size:.84rem; color:var(--muted); }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <a class="brand" href="/"><span class="badge">SR</span> SR KING IG Automation</a>
      <a href="/" style="font-size:.86rem;text-decoration:none;">Back to Dashboard &rarr;</a>
    </div>
    <main class="card">
      <h1>{safe_title}</h1>
      <div class="sub">{safe_sub}</div>
      {body_html}
    </main>
    <footer class="foot">
      <a href="/privacy">Privacy Policy</a>
      <a href="/terms">Terms of Service</a>
      <a href="/data-deletion">Data Deletion</a>
      <a href="/">Dashboard</a>
    </footer>
  </div>
</body>
</html>"""


def render_callback_page(delay: int, kind: str, title: str, msg: str, ok: bool) -> str:
    accent = "#22C55E" if ok else ("#F59E0B" if kind == "expired" else "#EF4444")
    icon_svg = SVG_CHECK if ok else (SVG_CLOCK if kind == "expired" else SVG_CROSS)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta http-equiv="refresh" content="{int(delay)};url=/" />
  <title>{html.escape(title)} | SR KING IG DM</title>
  <style>
    body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center; background:#0D0D0F; color:#F2EFE9; font-family:'Plus Jakarta Sans',-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; padding:24px; }}
    .box {{ max-width:440px; width:100%; background:#141418; border:1px solid rgba(242,239,233,.11); border-radius:6px; padding:28px; text-align:center; }}
    .ic {{ width:48px; height:48px; margin:0 auto 14px; border-radius:6px; border:1px solid rgba(242,239,233,.1); background:#0D0D0F; display:grid; place-items:center; }}
    h2 {{ margin:0 0 8px; font-size:1.2rem; color:{accent}; }}
    p {{ margin:0 0 20px; color:#A09F9B; font-size:.9rem; word-break:break-word; line-height:1.5; }}
    a {{ display:inline-block; padding:10px 18px; border-radius:4px; background:#D9385A; color:#F2EFE9; text-decoration:none; font-weight:600; font-size:.88rem; }}
    a:hover {{ background:#BE2A49; }}
  </style>
</head>
<body>
  <div class="box">
    <div class="ic">{icon_svg}</div>
    <h2>{html.escape(title)}</h2>
    <p>{html.escape(msg)}</p>
    <a href="/">Open Dashboard</a>
  </div>
</body>
</html>"""


PRIVACY_BODY = """
<p>SR KING IG Automation (<code>ig.srkings.in</code>) is a self-hosted creator tool that automates Instagram Reel comment replies and Direct Messages (DMs) using the official Meta Graph API.</p>
<h2>1. Information We Access</h2>
<ul>
  <li><strong>Connected Creator Account:</strong> Your Instagram Business/Creator Account ID, username, Unified Login system-user token, and Reel metadata (ID, caption, thumbnail, permalink) so you can attach auto-DM rules to specific Reels.</li>
  <li><strong>Webhook Interaction Events:</strong> Public Reel comments matching your configured keywords and follow-verification postbacks/DM replies sent by viewers who interact with your Reels.</li>
</ul>
<h2>2. How We Use Information</h2>
<ul>
  <li>To deliver the automated DM or public comment reply you configured for a specific Reel.</li>
  <li>To verify follower status (<code>is_user_follow_business</code>) when Follow-to-Unlock is enabled on a rule.</li>
  <li>To display recent automation activity logs (last 500 events) inside your PIN-protected dashboard.</li>
</ul>
<h2>3. Data Storage &amp; Sharing</h2>
<p>All rules, tokens, and recent logs are stored strictly in your own self-hosted SQLite database. We never sell, rent, or share user data with third-party advertisers or data brokers.</p>
<h2>4. Data Retention &amp; Deletion</h2>
<p>Logs automatically rotate to keep only the most recent 500 events, and stale deduplication/unlock records older than 30 days are automatically purged. You can disconnect your account at any time from your Facebook Business Integrations settings or request immediate deletion on our <a href="/data-deletion">Data Deletion page</a>.</p>
<h2>5. Contact</h2>
<p>For privacy inquiries, contact the site administrator via <code>srkings.in</code>.</p>
"""

TERMS_BODY = """
<p>By using SR KING IG Automation (<code>ig.srkings.in</code>), you agree to the following terms:</p>
<h2>1. Authorized Use</h2>
<p>This service is intended solely for Instagram Business and Creator accounts that you own or are explicitly authorized to manage. All messaging and comment actions must comply with Meta Platform Terms and Instagram Community Guidelines.</p>
<h2>2. User Responsibility</h2>
<p>You are responsible for keeping your Admin PIN, Meta App Secret, and access tokens confidential, and for ensuring that automated replies do not constitute spam or unauthorized solicitation.</p>
<h2>3. Service Availability</h2>
<p>Automation delivery depends on Meta Graph API uptime, webhook delivery, and valid account permissions. The tool is provided "as is" without warranty of uninterrupted availability.</p>
<h2>4. Account Revocation</h2>
<p>You may revoke access at any time through Facebook Settings &rarr; Business Integrations, which triggers our deauthorization endpoint and stops further API calls.</p>
"""


def render_dashboard_html() -> str:
    return _DASHBOARD_TEMPLATE.replace("__VERSION__", str(config.VERSION))


_DASHBOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#0D0D0F" />
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" href="/icon.svg" type="image/svg+xml" />
  <title>SR KING | IG Comment-to-DM v__VERSION__</title>
  <style>
    :root {
      --bg: #0D0D0F;
      --surface: #141418;
      --surface-2: #1C1C22;
      --input-bg: #0A0A0C;
      --border: rgba(242, 239, 233, 0.10);
      --border-strong: rgba(242, 239, 233, 0.18);
      --ink: #F2EFE9;
      --muted: #A09F9B;
      --accent: #D9385A;
      --accent-hover: #BE2A49;
      --accent-soft: rgba(217, 56, 90, 0.14);
      --green: #22C55E;
      --green-soft: rgba(34, 197, 94, 0.12);
      --amber: #F59E0B;
      --amber-soft: rgba(245, 158, 11, 0.12);
      --red: #EF4444;
      --red-soft: rgba(239, 68, 68, 0.12);
      --radius: 6px;
      --radius-sm: 4px;
      --font-sans: 'Plus Jakarta Sans', 'SF Pro Text', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      --font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }

    *, *::before, *::after { box-sizing: border-box; }
    html { scroll-behavior: smooth; background: var(--bg); color: var(--ink); }
    body {
      margin: 0;
      min-height: 100vh;
      background: var(--bg);
      color: var(--ink);
      font-family: var(--font-sans);
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }

    :focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }

    /* Sticky Topbar */
    .topbar {
      position: sticky;
      top: 0;
      z-index: 40;
      background: var(--bg);
      border-bottom: 1px solid var(--border);
    }
    .topbar-inner {
      max-width: 1120px;
      margin: 0 auto;
      padding: 12px 18px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      text-decoration: none;
      color: var(--ink);
    }
    .brand-mark {
      width: 32px;
      height: 32px;
      border-radius: var(--radius-sm);
      background: var(--accent);
      display: grid;
      place-items: center;
      font-weight: 800;
      font-size: 0.85rem;
      letter-spacing: -0.02em;
      color: var(--ink);
      flex-shrink: 0;
    }
    .brand-text strong { display: block; font-size: 0.94rem; letter-spacing: -0.01em; line-height: 1.2; }
    .brand-text span { font-size: 0.72rem; color: var(--muted); font-family: var(--font-mono); }

    .topnav { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
    .topnav a {
      color: var(--muted);
      text-decoration: none;
      font-size: 0.84rem;
      font-weight: 500;
      padding: 6px 10px;
      border-radius: var(--radius-sm);
      transition: color 0.14s, background-color 0.14s;
    }
    .topnav a:hover { color: var(--ink); background: var(--surface-2); }

    .topbar-right { display: flex; align-items: center; gap: 8px; }

    .status-dot-badge {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 10px;
      border-radius: var(--radius-sm);
      font: 700 0.72rem var(--font-mono);
      letter-spacing: 0.05em;
      border: 1px solid rgba(34, 197, 94, 0.35);
      background: var(--green-soft);
      color: var(--green);
    }
    .status-dot-badge i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
    .status-dot-badge.off { border-color: rgba(239, 68, 68, 0.35); background: var(--red-soft); color: var(--red); }
    .status-dot-badge.paused { border-color: rgba(245, 158, 11, 0.4); background: var(--amber-soft); color: var(--amber); }

    /* Container & Alerts */
    .container { max-width: 1120px; margin: 0 auto; padding: 24px 18px 64px; }

    .alert-strip {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      padding: 12px 16px;
      border-radius: var(--radius);
      border: 1px solid rgba(245, 158, 11, 0.4);
      background: var(--amber-soft);
      color: var(--ink);
      font-size: 0.86rem;
      margin-bottom: 16px;
    }
    .alert-strip.danger {
      border-color: rgba(239, 68, 68, 0.45);
      background: var(--red-soft);
    }

    /* Cards & Typography */
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 20px;
      margin-bottom: 18px;
      scroll-margin-top: 74px;
    }
    .card-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 16px;
    }
    .kicker {
      font: 700 0.7rem var(--font-mono);
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 4px;
    }
    h1, h2, h3 { margin: 0; letter-spacing: -0.02em; }
    .card-title { font-size: 1.1rem; font-weight: 700; color: var(--ink); }
    .muted { color: var(--muted); font-size: 0.86rem; }
    .mono { font-family: var(--font-mono); font-size: 0.8rem; word-break: break-word; }

    /* KPI Strip */
    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      margin-bottom: 18px;
    }
    .kpi {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 16px;
    }
    .kpi-label { font: 600 0.72rem var(--font-mono); color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
    .kpi-val { font-size: 1.4rem; font-weight: 800; margin-top: 4px; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .kpi-sub { font-size: 0.76rem; color: var(--muted); margin-top: 2px; }

    /* Forms & Buttons */
    .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
    label {
      display: block;
      font: 600 0.72rem var(--font-mono);
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.05em;
      margin-bottom: 6px;
    }
    input, textarea, select {
      width: 100%;
      color: var(--ink);
      background: var(--input-bg);
      border: 1px solid var(--border-strong);
      border-radius: var(--radius-sm);
      padding: 9px 12px;
      font: inherit;
      font-size: 0.9rem;
      outline: none;
      transition: border-color 0.14s;
    }
    input:focus, textarea:focus, select:focus { border-color: var(--accent); }
    textarea { min-height: 86px; resize: vertical; }
    select option { background: var(--surface); color: var(--ink); }

    button {
      cursor: pointer;
      font: 600 0.85rem var(--font-sans);
      color: var(--ink);
      background: var(--accent);
      border: 1px solid transparent;
      border-radius: var(--radius-sm);
      padding: 9px 15px;
      min-height: 38px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 7px;
      transition: background-color 0.14s, border-color 0.14s, opacity 0.14s;
    }
    button:hover { background: var(--accent-hover); }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    button.outline {
      background: var(--surface-2);
      color: var(--ink);
      border-color: var(--border-strong);
    }
    button.outline:hover { background: #26262E; }
    button.sm { padding: 6px 11px; min-height: 32px; font-size: 0.78rem; }
    button.danger {
      background: var(--red-soft);
      color: var(--red);
      border-color: rgba(239, 68, 68, 0.35);
    }
    button.danger:hover { background: rgba(239, 68, 68, 0.22); }
    button.amber {
      background: var(--amber-soft);
      color: var(--amber);
      border-color: rgba(245, 158, 11, 0.4);
    }
    button.amber:hover { background: rgba(245, 158, 11, 0.22); }

    .row-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .check-row { display: flex; align-items: center; gap: 9px; margin-top: 12px; }
    .check-row input[type="checkbox"] { width: 16px; height: 16px; accent-color: var(--accent); margin: 0; flex-shrink: 0; }
    .check-row label { margin: 0; text-transform: none; font-family: var(--font-sans); font-size: 0.87rem; color: var(--ink); cursor: pointer; font-weight: 500; }

    /* Badges */
    .status-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
    .tag {
      display: inline-flex;
      align-items: center;
      padding: 3px 8px;
      border-radius: var(--radius-sm);
      font: 600 0.71rem var(--font-mono);
      border: 1px solid var(--border-strong);
      background: var(--surface-2);
      color: var(--muted);
      font-variant-numeric: tabular-nums;
    }
    .tag.ok { border-color: rgba(34, 197, 94, 0.35); background: var(--green-soft); color: var(--green); }
    .tag.warn { border-color: rgba(239, 68, 68, 0.35); background: var(--red-soft); color: var(--red); }
    .tag.amber { border-color: rgba(245, 158, 11, 0.4); background: var(--amber-soft); color: var(--amber); }

    /* Connect Banner */
    .connect-banner {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      flex-wrap: wrap;
      padding: 16px 18px;
      border-radius: var(--radius);
      border: 1px solid var(--border-strong);
      background: var(--input-bg);
      margin-bottom: 16px;
    }
    .connect-banner h3 { font-size: 1.04rem; margin-bottom: 3px; }

    /* Meta URLs */
    .url-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin-top: 12px; }
    .url-row {
      display: flex;
      min-width: 0;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 9px 12px;
      border-radius: var(--radius-sm);
      background: var(--input-bg);
      border: 1px solid var(--border);
    }
    .url-row-info { min-width: 0; }
    .url-row-label { font: 600 0.68rem var(--font-mono); color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
    .url-row-val { font: 0.79rem var(--font-mono); color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

    /* Diagnostics Grid */
    .diag-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      margin-top: 12px;
    }
    .diag-box {
      padding: 12px;
      border-radius: var(--radius-sm);
      background: var(--input-bg);
      border: 1px solid var(--border);
    }
    .diag-box strong { display: block; font-size: 0.78rem; font-family: var(--font-mono); text-transform: uppercase; color: var(--muted); margin-bottom: 4px; }

    /* Reel Picker Grid */
    .reel-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
      gap: 12px;
      margin-top: 14px;
    }
    .reel-card {
      cursor: pointer;
      padding: 9px;
      border-radius: var(--radius);
      border: 1px solid var(--border);
      background: var(--input-bg);
      transition: border-color 0.14s, background-color 0.14s;
    }
    .reel-card:hover { border-color: var(--border-strong); background: var(--surface-2); }
    .reel-card.selected { border-color: var(--accent); background: var(--accent-soft); }
    .reel-thumb {
      display: block;
      width: 100%;
      aspect-ratio: 9 / 14;
      object-fit: cover;
      border-radius: var(--radius-sm);
      background: var(--surface-2);
      margin-bottom: 8px;
    }
    .reel-cap { font-size: 0.8rem; line-height: 1.35; color: var(--ink); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
    .reel-meta { font: 0.7rem var(--font-mono); color: var(--muted); margin-top: 4px; word-break: break-all; }
    .reel-link { display: inline-block; margin-top: 4px; color: #F4728D; font-size: 0.74rem; text-decoration: none; }
    .reel-link:hover { text-decoration: underline; }

    .selected-banner {
      margin-top: 14px;
      padding: 12px 14px;
      border-radius: var(--radius);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      border: 1px solid var(--accent);
      background: var(--accent-soft);
    }

    /* Rules & Logs */
    .rule-item, .log-item {
      padding: 14px 16px;
      margin-top: 10px;
      border-radius: var(--radius);
      border: 1px solid var(--border);
      background: var(--input-bg);
    }
    .rule-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    .kw { font: 700 0.94rem var(--font-mono); color: #F4728D; }
    .filter-bar { display: flex; gap: 6px; flex-wrap: wrap; }
    .filter-btn { background: var(--surface-2); color: var(--muted); border: 1px solid var(--border); padding: 5px 10px; min-height: 30px; font-size: 0.75rem; border-radius: var(--radius-sm); }
    .filter-btn.active { background: var(--accent-soft); color: var(--ink); border-color: var(--accent); }
    .search-input { max-width: 240px; padding: 6px 10px; font-size: 0.82rem; }

    /* Login */
    .login-wrap { max-width: 440px; margin: 56px auto; }
    .login-form { display: flex; gap: 10px; margin-top: 14px; }

    /* Footer */
    .site-footer {
      max-width: 1120px;
      margin: 0 auto;
      padding: 20px 18px 40px;
      border-top: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      font-size: 0.82rem;
      color: var(--muted);
    }
    .site-footer a { color: var(--muted); text-decoration: none; }
    .site-footer a:hover { color: var(--ink); text-decoration: underline; }

    /* Toast */
    #toast {
      position: fixed;
      top: 16px;
      right: 16px;
      z-index: 90;
      padding: 10px 14px;
      border-radius: var(--radius-sm);
      background: var(--surface-2);
      border: 1px solid var(--border-strong);
      color: var(--ink);
      font-size: 0.84rem;
      font-weight: 500;
      opacity: 0;
      pointer-events: none;
      transform: translateY(-6px);
      transition: opacity 0.16s, transform 0.16s;
    }
    #toast.show { opacity: 1; transform: translateY(0); }

    .hidden { display: none !important; }
    .divider { margin: 16px 0; border: 0; border-top: 1px solid var(--border); }

    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after { transition: none !important; scroll-behavior: auto !important; }
    }
    @media (max-width: 820px) {
      .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .grid-2, .url-list, .diag-grid { grid-template-columns: minmax(0, 1fr); }
    }
    @media (max-width: 520px) {
      .container { padding: 16px 12px 48px; }
      .card { padding: 15px; }
      .topbar-inner { padding: 10px 12px; }
      .topnav { width: 100%; order: 3; border-top: 1px solid var(--border); padding-top: 8px; justify-content: space-between; }
      .topnav a { padding: 5px 8px; font-size: 0.8rem; }
      .login-form { flex-direction: column; }
      .search-input { max-width: 100%; }
    }
  </style>
</head>
<body>
  <div id="toast" role="status" aria-live="polite"></div>

  <header class="topbar">
    <div class="topbar-inner">
      <a class="brand" href="#sec-setup">
        <span class="brand-mark">SR</span>
        <span class="brand-text">
          <strong>SR KING IG DM</strong>
          <span>Automation Engine v__VERSION__</span>
        </span>
      </a>

      <nav class="topnav hidden" id="main-nav" aria-label="Dashboard sections">
        <a href="#sec-setup">Setup</a>
        <a href="#sec-create">Create Rule</a>
        <a href="#sec-rules">Rules</a>
        <a href="#sec-logs">Logs</a>
      </nav>

      <div class="topbar-right">
        <span class="status-dot-badge off" id="live-badge"><i></i><span id="live-txt">OFFLINE</span></span>
        <div id="auth-controls"></div>
      </div>
    </div>
  </header>

  <main class="container">
    <section id="login-box" class="card login-wrap">
      <div class="kicker">Admin Access</div>
      <h1 class="card-title" style="font-size:1.3rem;">Unlock SR KING Dashboard</h1>
      <p class="muted" style="margin-top:6px;">Enter your <code>ADMIN_PIN</code> to manage Instagram connection, per-Reel rules, Follow Gate, diagnostics, and live logs.</p>
      <div class="login-form">
        <input type="password" id="pin-input" placeholder="Enter PIN" autocomplete="current-password" aria-label="Admin PIN" />
        <button id="login-btn" type="button">Unlock</button>
      </div>
      <p id="login-err" class="muted" style="color:var(--red); margin:10px 0 0;"></p>
    </section>

    <div id="app-panel" class="hidden">
      <div id="pin-warning-banner" class="alert-strip danger hidden">
        <span><strong>Security Warning:</strong> Default <code>ADMIN_PIN</code> is active. Set a private PIN in API &amp; PIN Settings.</span>
        <button id="open-pin-settings-btn" class="outline sm" type="button">Change PIN</button>
      </div>

      <div id="maintenance-banner" class="alert-strip hidden">
        <span><strong>Maintenance Mode Active:</strong> Live webhook comments and follow checks are paused. Incoming webhooks still return 200 OK.</span>
        <button id="resume-automation-btn" class="sm" type="button">Resume Automation</button>
      </div>

      <div class="kpi-grid">
        <div class="kpi">
          <div class="kpi-label">Instagram Account</div>
          <div class="kpi-val" id="kpi-acct" style="font-size:1.12rem;">Not Linked</div>
          <div class="kpi-sub" id="kpi-acct-sub">Click Connect below</div>
        </div>
        <div class="kpi">
          <div class="kpi-label">Active Rules</div>
          <div class="kpi-val" id="kpi-rules">0</div>
          <div class="kpi-sub" id="kpi-rules-sub">0 total saved</div>
        </div>
        <div class="kpi">
          <div class="kpi-label">Total Hits / Unlocks</div>
          <div class="kpi-val" id="kpi-sent">0 / 0</div>
          <div class="kpi-sub" id="kpi-sent-sub">Across saved rules</div>
        </div>
        <div class="kpi">
          <div class="kpi-label">Webhook Security</div>
          <div class="kpi-val" id="kpi-sec" style="font-size:1.12rem;">OFF</div>
          <div class="kpi-sub" id="kpi-db">Checking DB...</div>
        </div>
      </div>

      <!-- Section 1: Setup & Diagnostics -->
      <section id="sec-setup" class="card">
        <div class="card-head">
          <div>
            <div class="kicker">Connection &amp; Meta Dashboard</div>
            <h2 class="card-title">Instagram Login, Health &amp; Webhook Setup</h2>
          </div>
          <div class="row-actions">
            <button id="maint-toggle-btn" class="outline sm" type="button">Pause Automation</button>
            <button id="diag-btn" class="outline sm" type="button">Run Diagnostics</button>
            <button id="toggle-settings-btn" class="outline sm" type="button">API &amp; PIN Settings</button>
          </div>
        </div>

        <div class="connect-banner">
          <div>
            <h3 id="connect-title">Instagram not connected</h3>
            <div class="muted" id="connect-sub">Connect via Meta Unified Login to store your assigned Instagram account and system-user token automatically.</div>
            <div class="mono muted" id="connect-msg" style="margin-top:6px;"></div>
          </div>
          <button id="connect-btn" type="button">Connect Instagram</button>
        </div>

        <div id="diag-panel" class="hidden" style="margin-bottom:16px;">
          <div class="kicker">Live System Diagnostics</div>
          <div class="diag-grid" id="diag-grid"></div>
        </div>

        <div class="kicker" style="margin-top:14px;">Meta App Dashboard URLs (1-Click Copy)</div>
        <div class="muted" style="font-size:0.82rem;">Meta Webhook fields required: <strong>comments</strong>, <strong>messages</strong>, and <strong>messaging_postbacks</strong></div>
        <div class="url-list" id="meta-urls"></div>

        <div class="status-row" id="env-status"></div>

        <div id="settings-drawer" class="hidden">
          <hr class="divider" />
          <div class="kicker" style="margin-bottom:10px;">Save Meta Credentials (No Re-Deploy Needed)</div>
          <div class="grid-2">
            <div>
              <label for="s-appid">Meta App ID (App Settings &rarr; Basic)</label>
              <input id="s-appid" placeholder="Numeric Meta App ID" />
            </div>
            <div>
              <label for="s-secret">Meta App Secret (OAuth + Webhook Security)</label>
              <input id="s-secret" type="password" placeholder="Leave blank to keep current secret" />
            </div>
            <div>
              <label for="s-config">Unified Login Configuration ID</label>
              <input id="s-config" inputmode="numeric" placeholder="Numeric Configuration ID from Meta" />
            </div>
            <div>
              <label for="s-token">IG_ACCESS_TOKEN (Manual Override)</label>
              <input id="s-token" type="password" placeholder="Leave blank to keep current token" />
            </div>
            <div>
              <label for="s-uid">IG_USER_ID</label>
              <input id="s-uid" placeholder="Numeric Instagram Business Account ID" />
            </div>
            <div>
              <label for="s-verify">WEBHOOK_VERIFY_TOKEN</label>
              <input id="s-verify" placeholder="srking_dm_verify_2026" />
            </div>
            <div>
              <label for="s-host">Instagram API Host</label>
              <select id="s-host">
                <option value="graph.facebook.com">graph.facebook.com (Unified Login / Business)</option>
                <option value="graph.instagram.com">graph.instagram.com (Instagram Direct Login)</option>
              </select>
            </div>
            <div>
              <label for="s-ver">Graph API Version</label>
              <input id="s-ver" placeholder="v27.0" />
            </div>
            <div>
              <label for="s-own">Own Username (Anti-Loop)</label>
              <input id="s-own" placeholder="srking5306" />
            </div>
            <div>
              <label for="s-pin">New Admin PIN (Optional)</label>
              <input id="s-pin" type="password" placeholder="Leave blank to keep current PIN" />
            </div>
          </div>
          <div class="row-actions" style="margin-top:14px;">
            <button id="save-settings-btn" type="button">Save Settings</button>
            <span id="settings-msg" class="mono muted"></span>
          </div>
        </div>
      </section>

      <!-- Section 2: Create / Edit Rule -->
      <section id="sec-create" class="card">
        <div class="card-head">
          <div>
            <div class="kicker">Step 1 &amp; Step 2</div>
            <h2 class="card-title" id="form-title">Create Per-Reel Auto-DM Rule</h2>
          </div>
          <button id="load-reels-btn" class="sm" type="button">Load My Instagram Reels</button>
        </div>

        <div class="check-row" style="margin-top:0;">
          <input type="checkbox" id="group-pairs-chk" checked />
          <label for="group-pairs-chk" style="color:var(--muted); font-size:0.84rem;">
            Auto-link Trial + Public Reel pairs (prefers public Reel thumbnail automatically)
          </label>
        </div>

        <div id="reels-status" class="mono muted" style="margin-top:8px;"></div>
        <div id="reels-grid" class="reel-grid hidden"></div>

        <div id="selected-reel-box" class="selected-banner hidden">
          <div>
            <div class="kicker" id="sel-reel-badge" style="margin-bottom:2px; color:var(--ink);">SELECTED REEL</div>
            <div id="sel-reel-label" style="font-size:0.9rem; font-weight:600;"></div>
            <div id="sel-reel-id" class="mono muted"></div>
          </div>
          <button id="clear-reel-btn" class="outline sm" type="button">Change Reel</button>
        </div>

        <hr class="divider" />
        <input type="hidden" id="edit-rule-id" value="" />
        <div class="grid-2">
          <div>
            <label for="r-media">Specific Reel Media ID(s)</label>
            <input id="r-media" placeholder="Click a Reel above or paste Media ID" />
          </div>
          <div>
            <label for="r-kw">Trigger Keyword(s) (comma separated, or * for any comment)</label>
            <input id="r-kw" placeholder="APK, LINK, CODE" />
          </div>
        </div>

        <div class="check-row">
          <input type="checkbox" id="r-req-follow" checked />
          <label for="r-req-follow"><strong>Require Follow to Unlock DM</strong> (Verifies live follow status before sending link)</label>
        </div>

        <div id="follow-prompt-box" style="margin-top:12px;">
          <label for="r-follow-prompt">Follow-Gate Message (Optional: blank uses default Hinglish prompt; supports {username})</label>
          <input id="r-follow-prompt" placeholder="Hey @{username}! Link unlock karne ke liye pehle @srking5306 ko Follow karo, phir neeche button dabao." />
        </div>

        <div style="margin-top:12px;">
          <label for="r-dm">Final Unlocked Auto-DM Message (Supports {username})</label>
          <textarea id="r-dm" placeholder="Hey @{username}, here is your direct link: https://srkings.in"></textarea>
        </div>

        <div style="margin-top:12px;">
          <label for="r-pub">Public Comment Reply (Optional: separate variants with | to rotate replies)</label>
          <input id="r-pub" placeholder="Check your DM! | Sent to your inbox | Link bhej diya" />
        </div>

        <div class="check-row">
          <input type="checkbox" id="r-all-reels" />
          <label for="r-all-reels" style="color:var(--muted); font-size:0.84rem;">
            Fallback mode: apply to ALL Reels (*) instead of a single Reel
          </label>
        </div>

        <div class="row-actions" style="margin-top:16px;">
          <button id="add-rule-btn" type="button">Save Per-Reel Rule</button>
          <button id="cancel-edit-btn" class="outline hidden" type="button">Cancel Edit</button>
          <button id="sim-btn" class="outline" type="button">Test Comment</button>
          <button id="sim-follow-ok-btn" class="outline sm" type="button">Test Follow: YES</button>
          <button id="sim-follow-no-btn" class="outline sm" type="button">Test Follow: NO</button>
        </div>
        <div id="sim-out" class="mono muted" style="margin-top:10px;"></div>
      </section>

      <!-- Section 3: Saved Rules -->
      <section id="sec-rules" class="card">
        <div class="card-head">
          <div>
            <div class="kicker">Automation Rules</div>
            <h2 class="card-title">Saved Per-Reel Rules</h2>
          </div>
          <div class="row-actions">
            <input id="rule-search" class="search-input" placeholder="Search rules (press /)" aria-label="Search rules" />
            <button id="export-rules-btn" class="outline sm" type="button">Export JSON</button>
            <button id="import-rules-btn" class="outline sm" type="button">Import JSON</button>
            <input type="file" id="import-file-input" accept=".json,application/json" class="hidden" />
            <span class="tag" id="rules-count-pill">0 rules</span>
          </div>
        </div>
        <div id="rules-list"></div>
      </section>

      <!-- Section 4: Live Logs -->
      <section id="sec-logs" class="card">
        <div class="card-head">
          <div>
            <div class="kicker">Real-Time Monitor</div>
            <h2 class="card-title">Webhook Activity Log</h2>
          </div>
          <div class="row-actions">
            <div class="filter-bar" id="log-filters">
              <button class="filter-btn active" data-f="all" type="button">All</button>
              <button class="filter-btn" data-f="good" type="button">DMs &amp; Unlocks</button>
              <button class="filter-btn" data-f="err" type="button">Errors</button>
              <button class="filter-btn" data-f="sim" type="button">Simulated</button>
            </div>
            <button id="refresh-btn" class="outline sm" type="button">Refresh</button>
            <button id="clear-logs-btn" class="danger sm" type="button">Clear</button>
          </div>
        </div>
        <div id="logs-list"></div>
      </section>
    </div>
  </main>

  <footer class="site-footer">
    <span>SR KING IG Comment-to-DM Engine v__VERSION__</span>
    <div class="row-actions">
      <a href="/privacy">Privacy Policy</a>
      <a href="/terms">Terms of Service</a>
      <a href="/data-deletion">Data Deletion</a>
      <a href="/health" target="_blank" rel="noopener">Health JSON</a>
    </div>
  </footer>

  <script>
    let PIN = sessionStorage.getItem('srk_igdm_pin') || '';
    let selectedReel = { id: '', label: '', thumb: '', permalink: '', pair_count: 1 };
    let cachedRules = [];
    let cachedLogs = [];
    let cachedEnv = {};
    let logFilter = 'all';
    let ruleSearch = '';
    let lastSimRuleId = null;

    const loginBox = document.getElementById('login-box');
    const appPanel = document.getElementById('app-panel');
    const mainNav = document.getElementById('main-nav');

    function esc(s) {
      return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }
    function safeUrl(u) {
      return /^https?:\/\//i.test(String(u || '').trim()) ? String(u).trim() : '';
    }

    let toastTimer = null;
    function showToast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
    }

    async function copyText(txt, label) {
      try {
        await navigator.clipboard.writeText(txt);
        showToast('Copied ' + label);
      } catch (e) {
        const ta = document.createElement('textarea');
        ta.value = txt;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        showToast('Copied ' + label);
      }
    }

    async function api(path, opts = {}) {
      const headers = Object.assign({ 'Content-Type': 'application/json', 'X-Admin-Pin': PIN }, opts.headers || {});
      const res = await fetch(path, Object.assign({}, opts, { headers }));
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
      return data;
    }

    function renderMetaUrls(base) {
      const origin = (base || window.location.origin).replace(/\/$/, '');
      const items = [
        ['Valid OAuth Redirect URI', origin + '/auth/callback'],
        ['Webhook Callback URL', origin + '/webhook'],
        ['Privacy Policy URL', origin + '/privacy'],
        ['Terms of Service URL', origin + '/terms'],
        ['Data Deletion URL', origin + '/data-deletion'],
        ['Deauthorize Callback URL', origin + '/auth/deauthorize'],
      ];
      document.getElementById('meta-urls').innerHTML = items.map(([label, url]) => `
        <div class="url-row">
          <div class="url-row-info">
            <div class="url-row-label">${esc(label)}</div>
            <div class="url-row-val" title="${esc(url)}">${esc(url)}</div>
          </div>
          <button class="outline sm" type="button" data-copy-url="${esc(url)}" data-copy-label="${esc(label)}">Copy</button>
        </div>
      `).join('');
    }

    function setSelectedReel(id, label, thumb = '', permalink = '', pairCount = 1) {
      selectedReel = { id, label, thumb, permalink, pair_count: pairCount };
      document.getElementById('r-media').value = id;
      document.getElementById('r-all-reels').checked = (id === '*');
      document.getElementById('r-media').disabled = (id === '*');
      const box = document.getElementById('selected-reel-box');
      if (id && id !== '*') {
        const count = id.split(',').filter(Boolean).length;
        document.getElementById('sel-reel-badge').textContent = count > 1 ? `SELECTED PAIR (${count} REELS LINKED)` : 'SELECTED REEL';
        document.getElementById('sel-reel-label').textContent = label || 'Specific Instagram Reel';
        document.getElementById('sel-reel-id').textContent = 'Media ID(s): ' + id;
        box.classList.remove('hidden');
      } else {
        box.classList.add('hidden');
      }
      document.querySelectorAll('.reel-card').forEach(el => {
        el.classList.toggle('selected', el.dataset.id === id);
      });
    }

    function renderRules() {
      const rulesEl = document.getElementById('rules-list');
      const q = ruleSearch.trim().toLowerCase();
      const filtered = q ? cachedRules.filter(r =>
        (r.keyword || '').toLowerCase().includes(q) ||
        (r.media_label || '').toLowerCase().includes(q) ||
        (r.media_id || '').toLowerCase().includes(q) ||
        (r.dm_text || '').toLowerCase().includes(q)
      ) : cachedRules;

      document.getElementById('rules-count-pill').textContent = `${filtered.length} of ${cachedRules.length}`;
      rulesEl.innerHTML = filtered.length ? filtered.map(r => {
        const idCount = r.media_id === '*' ? 0 : r.media_id.split(',').filter(Boolean).length;
        const badgeText = r.media_id === '*' ? 'ALL REELS (*)' : (idCount > 1 ? `${idCount} REELS LINKED` : 'REEL: ' + esc(r.media_id));
        const hits = Number(r.hit_count || 0);
        const unlocks = Number(r.unlock_count || 0);
        return `
        <div class="rule-item" style="opacity:${r.enabled ? '1' : '0.58'};">
          <div class="rule-head">
            <div class="row-actions">
              <span class="kw">${esc(r.keyword)}</span>
              <span class="tag ${r.media_id === '*' ? 'warn' : 'ok'}">${badgeText}</span>
              <span class="tag ${r.require_follow ? 'amber' : ''}">${r.require_follow ? 'FOLLOW GATE ON' : 'DIRECT DM'}</span>
              <span class="tag">${hits} hits / ${unlocks} unlocks</span>
            </div>
            <div class="row-actions">
              <button class="outline sm" type="button" onclick="toggleRule(${r.id}, ${r.enabled ? 0 : 1})">${r.enabled ? 'Pause' : 'Enable'}</button>
              <button class="outline sm" type="button" onclick="cloneRule(${r.id})">Clone</button>
              <button class="outline sm" type="button" onclick="editRule(${r.id})">Edit</button>
              <button class="danger sm" type="button" onclick="delRule(${r.id})">Delete</button>
            </div>
          </div>
          ${r.media_label ? `<div class="muted" style="margin-top:8px;"><strong>Reel:</strong> ${esc(r.media_label)}</div>` : ''}
          <div style="margin-top:6px; font-size:0.89rem;"><strong>Unlocked DM:</strong> ${esc(r.dm_text)}</div>
          ${r.public_reply ? `<div class="muted" style="margin-top:4px;"><strong>Public Reply:</strong> ${esc(r.public_reply)}</div>` : ''}
          ${r.last_triggered_at ? `<div class="mono muted" style="margin-top:6px;">Last triggered: ${esc(r.last_triggered_at)}</div>` : ''}
        </div>
      `;
      }).join('') : '<p class="muted" style="margin:10px 0 0;">No matching rules found. Click "Load My Instagram Reels" above to attach a rule to a specific Reel.</p>';
    }

    function renderLogs() {
      const logsEl = document.getElementById('logs-list');
      const goodSet = new Set(['DM_SENT', 'DM_UNLOCKED', 'FOLLOW_GATE_SENT', 'CONNECTED', 'TOKEN_REFRESHED']);
      const simSet = new Set(['SIMULATED', 'SIMULATED_UNLOCKED', 'SIMULATED_NOT_FOLLOWING']);
      const errSet = new Set(['DM_ERROR', 'WEBHOOK_ERROR', 'VERIFY_ERROR', 'CONFIG_MISSING', 'TOKEN_REFRESH_FAILED', 'MAINTENANCE_ERROR']);
      const filtered = cachedLogs.filter(l => {
        if (logFilter === 'good') return goodSet.has(l.status);
        if (logFilter === 'sim') return simSet.has(l.status);
        if (logFilter === 'err') return errSet.has(l.status);
        return true;
      });
      logsEl.innerHTML = filtered.length ? filtered.map(l => {
        const cls = (goodSet.has(l.status) || simSet.has(l.status) || l.status === 'WEBHOOK_RAW') ? 'ok' : ((l.status === 'NOT_FOLLOWING' || l.status === 'PAUSED') ? 'amber' : 'warn');
        return `
        <div class="log-item">
          <div class="rule-head">
            <span class="mono"><strong>@${esc(l.username)}</strong>${l.comment_text ? ': "' + esc(l.comment_text) + '"' : ''}</span>
            <span class="tag ${cls}">${esc(l.status)}</span>
          </div>
          <div class="mono muted" style="margin-top:6px;">${esc(l.created_at)} | Reel: ${esc(l.media_id || '-')} | KW: ${esc(l.matched_keyword)} | ${esc(l.detail)}</div>
        </div>
      `;
      }).join('') : '<p class="muted" style="margin:10px 0 0;">No matching webhook events yet.</p>';
    }

    function renderConnect(env) {
      cachedEnv = env;
      const ok = env.token_set && env.user_id_set;
      document.getElementById('connect-title').textContent = ok ? ('Connected: @' + (env.own_username || env.user_id)) : 'Instagram not connected';
      document.getElementById('connect-sub').textContent = ok
        ? (env.token_kind === 'system_user' ? 'Unified Login system-user token is active and ready.' : (env.token_kind === 'page' ? 'Legacy Page token active.' : 'Manual token active.'))
        : 'Connect via Meta Unified Login so your Instagram account and system-user token save automatically.';
      document.getElementById('connect-btn').textContent = ok ? 'Reconnect Instagram' : 'Connect Instagram';
      window._redirectUri = env.redirect_uri || '';

      document.getElementById('kpi-acct').textContent = ok ? '@' + (env.own_username || env.user_id) : 'Not Linked';
      document.getElementById('kpi-acct').style.color = ok ? 'var(--green)' : 'var(--amber)';
      document.getElementById('kpi-acct-sub').textContent = ok ? (env.token_kind === 'system_user' ? 'Unified Login Token' : env.graph_host) : 'Connect in Setup below';
      document.getElementById('kpi-sec').textContent = env.signature_check ? 'HMAC ON' : 'OFF';
      document.getElementById('kpi-sec').style.color = env.signature_check ? 'var(--green)' : 'var(--amber)';
      document.getElementById('kpi-db').textContent = env.persistent_db ? 'Persistent SQLite (WAL)' : 'Temporary DB';

      document.getElementById('pin-warning-banner').classList.toggle('hidden', !env.default_pin_warning);
      document.getElementById('maintenance-banner').classList.toggle('hidden', !env.maintenance_mode);
      const maintBtn = document.getElementById('maint-toggle-btn');
      maintBtn.textContent = env.maintenance_mode ? 'Resume Automation' : 'Pause Automation';
      maintBtn.classList.toggle('amber', Boolean(env.maintenance_mode));
      maintBtn.classList.toggle('outline', !env.maintenance_mode);
    }

    function setLive(on) {
      const badge = document.getElementById('live-badge');
      const txt = document.getElementById('live-txt');
      badge.classList.remove('off', 'paused');
      if (!on) {
        badge.classList.add('off');
        txt.textContent = 'OFFLINE';
      } else if (cachedEnv.maintenance_mode) {
        badge.classList.add('paused');
        txt.textContent = 'PAUSED';
      } else {
        txt.textContent = 'LIVE';
      }
    }

    async function loadState(live = false) {
      const data = await api('/api/state');
      cachedRules = data.rules || [];
      cachedLogs = data.logs || [];
      loginBox.classList.add('hidden');
      appPanel.classList.remove('hidden');
      mainNav.classList.remove('hidden');

      if (!document.getElementById('logout-btn')) {
        document.getElementById('auth-controls').innerHTML = '<button class="outline sm" id="logout-btn" type="button">Lock</button>';
        document.getElementById('logout-btn').onclick = () => {
          sessionStorage.removeItem('srk_igdm_pin');
          PIN = '';
          location.reload();
        };
      }

      const env = data.env;
      renderConnect(env);
      setLive(true);

      if (!live) {
        const baseFromRedirect = (env.redirect_uri || '').replace(/\/auth\/callback$/, '');
        renderMetaUrls(baseFromRedirect || window.location.origin);
        document.getElementById('s-appid').value = env.app_id || '';
        document.getElementById('s-config').value = env.login_config_id || '';
        document.getElementById('s-uid').value = env.user_id || '';
        document.getElementById('s-verify').value = env.verify_token || '';
        document.getElementById('s-host').value = env.graph_host || 'graph.facebook.com';
        document.getElementById('s-ver').value = env.graph_version || 'v27.0';
        document.getElementById('s-own').value = env.own_username || 'srking5306';
      }

      document.getElementById('env-status').innerHTML = `
        <span class="tag ${env.token_set ? 'ok' : 'warn'}">TOKEN: ${env.token_set ? 'SET' : 'MISSING'}</span>
        <span class="tag ${env.user_id_set ? 'ok' : 'warn'}">IG_USER_ID: ${env.user_id_set ? esc(env.user_id) : 'MISSING'}</span>
        <span class="tag ok">VERIFY: ${esc(env.verify_token)}</span>
        <span class="tag ok">API: ${esc(env.graph_host)}/${esc(env.graph_version || 'v27.0')}</span>
        <span class="tag ${env.signature_check ? 'ok' : 'amber'}">HMAC SIG: ${env.signature_check ? 'ON' : 'OFF'}</span>
        <span class="tag ${env.persistent_db ? 'ok' : 'warn'}">DB: ${env.persistent_db ? 'PERSISTENT' : 'TEMP'}</span>
      `;

      const activeRules = cachedRules.filter(r => r.enabled).length;
      document.getElementById('kpi-rules').textContent = String(activeRules);
      document.getElementById('kpi-rules-sub').textContent = `${cachedRules.length} total saved`;

      const totalHits = cachedRules.reduce((s, r) => s + Number(r.hit_count || 0), 0);
      const totalUnlocks = cachedRules.reduce((s, r) => s + Number(r.unlock_count || 0), 0);
      document.getElementById('kpi-sent').textContent = `${totalHits} / ${totalUnlocks}`;
      document.getElementById('kpi-sent-sub').textContent = `${cachedLogs.length} recent events loaded`;

      const ruleSig = JSON.stringify(cachedRules.map(r => [r.id, r.enabled, r.hit_count, r.unlock_count, r.keyword, r.media_id]));
      if (!live || ruleSig !== window._ruleSig) {
        window._ruleSig = ruleSig;
        renderRules();
      }

      const logSig = JSON.stringify(cachedLogs.map(l => l.id));
      if (logSig !== window._logSig) {
        window._logSig = logSig;
        renderLogs();
      }
    }

    window.delRule = async (id) => {
      if (!confirm('Delete Rule #' + id + '?')) return;
      await api('/api/rules/' + id, { method: 'DELETE' });
      showToast('Rule deleted');
      loadState();
    };

    window.toggleRule = async (id, enabled) => {
      await api('/api/rules/' + id, { method: 'PATCH', body: JSON.stringify({ enabled }) });
      showToast(enabled ? 'Rule enabled' : 'Rule paused');
      loadState();
    };

    window.cloneRule = (id) => {
      const r = cachedRules.find(x => x.id === id);
      if (!r) return;
      document.getElementById('edit-rule-id').value = '';
      document.getElementById('form-title').textContent = 'Clone Rule #' + r.id + ' (Select a new Reel)';
      document.getElementById('add-rule-btn').textContent = 'Save Cloned Rule';
      document.getElementById('cancel-edit-btn').classList.remove('hidden');
      document.getElementById('r-kw').value = r.keyword;
      document.getElementById('r-dm').value = r.dm_text;
      document.getElementById('r-pub').value = r.public_reply || '';
      document.getElementById('r-req-follow').checked = Boolean(r.require_follow);
      document.getElementById('r-follow-prompt').value = r.follow_prompt || '';
      document.getElementById('follow-prompt-box').classList.toggle('hidden', !r.require_follow);
      setSelectedReel('', '');
      document.getElementById('sec-create').scrollIntoView({ behavior: 'smooth', block: 'start' });
      showToast('Rule loaded into form. Pick a Reel to save.');
    };

    window.editRule = (id) => {
      const r = cachedRules.find(x => x.id === id);
      if (!r) return;
      document.getElementById('edit-rule-id').value = String(r.id);
      document.getElementById('form-title').textContent = 'Editing Rule #' + r.id;
      document.getElementById('add-rule-btn').textContent = 'Update Rule';
      document.getElementById('cancel-edit-btn').classList.remove('hidden');
      document.getElementById('r-kw').value = r.keyword;
      document.getElementById('r-dm').value = r.dm_text;
      document.getElementById('r-pub').value = r.public_reply || '';
      document.getElementById('r-req-follow').checked = Boolean(r.require_follow);
      document.getElementById('r-follow-prompt').value = r.follow_prompt || '';
      document.getElementById('follow-prompt-box').classList.toggle('hidden', !r.require_follow);
      setSelectedReel(r.media_id, r.media_label || '', r.media_thumb || '', r.media_permalink || '');
      document.getElementById('sec-create').scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    function resetRuleForm() {
      document.getElementById('edit-rule-id').value = '';
      document.getElementById('form-title').textContent = 'Create Per-Reel Auto-DM Rule';
      document.getElementById('add-rule-btn').textContent = 'Save Per-Reel Rule';
      document.getElementById('cancel-edit-btn').classList.add('hidden');
      document.getElementById('r-kw').value = '';
      document.getElementById('r-dm').value = '';
      document.getElementById('r-pub').value = '';
      document.getElementById('r-follow-prompt').value = '';
      document.getElementById('r-req-follow').checked = true;
      document.getElementById('follow-prompt-box').classList.remove('hidden');
    }

    async function toggleMaintenance(targetState) {
      try {
        await api('/api/settings', { method: 'POST', body: JSON.stringify({ MAINTENANCE_MODE: targetState ? '1' : '0' }) });
        showToast(targetState ? 'Automation paused' : 'Automation resumed');
        await loadState();
      } catch (e) {
        showToast('Error: ' + e.message);
      }
    }

    document.getElementById('maint-toggle-btn').onclick = () => toggleMaintenance(!cachedEnv.maintenance_mode);
    document.getElementById('resume-automation-btn').onclick = () => toggleMaintenance(false);
    document.getElementById('open-pin-settings-btn').onclick = () => {
      document.getElementById('settings-drawer').classList.remove('hidden');
      const el = document.getElementById('s-pin');
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      setTimeout(() => el.focus(), 250);
    };

    document.getElementById('diag-btn').onclick = async () => {
      const panel = document.getElementById('diag-panel');
      const grid = document.getElementById('diag-grid');
      panel.classList.remove('hidden');
      grid.innerHTML = '<div class="diag-box"><span class="mono muted">Running live Meta &amp; DB checks...</span></div>';
      try {
        const d = await api('/api/diagnostics');
        const upMins = Math.floor((d.uptime_sec || 0) / 60);
        grid.innerHTML = `
          <div class="diag-box">
            <strong>Meta Token Check</strong>
            <span class="tag ${d.token_check.ok ? 'ok' : 'warn'}">${d.token_check.ok ? 'OK' : 'FAILED'}</span>
            <div class="mono muted" style="margin-top:6px;">${esc(d.token_check.detail)}</div>
          </div>
          <div class="diag-box">
            <strong>Webhook Subscription</strong>
            <span class="tag ${d.subscription_check.ok ? 'ok' : 'amber'}">${d.subscription_check.ok ? 'SUBSCRIBED' : 'CHECK'}</span>
            <div class="mono muted" style="margin-top:6px;">${esc(d.subscription_check.detail)}</div>
          </div>
          <div class="diag-box">
            <strong>SQLite Storage</strong>
            <div class="mono">${esc(d.db.persistent ? 'Persistent' : 'Temporary')} | ${esc(d.db.size_kb)} KB</div>
            <div class="mono muted" style="margin-top:4px;">Pending unlocks: ${d.db.pending_active} | Completed: ${d.db.unlocked_total} | Processed IDs: ${d.db.counts.processed_comments}</div>
          </div>
          <div class="diag-box">
            <strong>Runtime Status</strong>
            <div class="mono">Engine v${esc(d.version)} | Uptime: ${upMins}m | API: ${esc(d.graph_host)}/${esc(d.graph_version)}</div>
            <div class="mono muted" style="margin-top:4px;">HMAC: ${d.signature_check ? 'ON' : 'OFF'} | Maintenance: ${d.maintenance_mode ? 'PAUSED' : 'ACTIVE'}</div>
          </div>
        `;
      } catch (e) {
        grid.innerHTML = `<div class="diag-box"><span class="tag warn">ERROR</span><div class="mono muted" style="margin-top:6px;">${esc(e.message)}</div></div>`;
      }
    };

    document.getElementById('cancel-edit-btn').onclick = resetRuleForm;
    document.getElementById('clear-reel-btn').onclick = () => setSelectedReel('', '');
    document.getElementById('r-req-follow').onchange = (e) => {
      document.getElementById('follow-prompt-box').classList.toggle('hidden', !e.target.checked);
    };
    document.getElementById('r-all-reels').onchange = (e) => {
      if (e.target.checked) setSelectedReel('*', 'All Reels Fallback');
      else setSelectedReel('', '');
    };
    document.getElementById('toggle-settings-btn').onclick = () => {
      document.getElementById('settings-drawer').classList.toggle('hidden');
    };

    document.getElementById('rule-search').addEventListener('input', (e) => {
      ruleSearch = e.target.value;
      renderRules();
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === '/' && document.activeElement.tagName !== 'INPUT' && document.activeElement.tagName !== 'TEXTAREA') {
        if (!appPanel.classList.contains('hidden')) {
          e.preventDefault();
          document.getElementById('rule-search').focus();
        }
      } else if (e.key === 'Escape') {
        document.getElementById('settings-drawer').classList.add('hidden');
        document.getElementById('diag-panel').classList.add('hidden');
      }
    });

    document.getElementById('export-rules-btn').onclick = async () => {
      try {
        const res = await api('/api/rules/export');
        const blob = new Blob([JSON.stringify(res.rules || [], null, 2)], { type: 'application/json' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = 'igdmrules.json';
        a.click();
        URL.revokeObjectURL(a.href);
        showToast('Exported ' + (res.rules || []).length + ' rule(s)');
      } catch (e) {
        showToast('Export failed: ' + e.message);
      }
    };

    document.getElementById('import-rules-btn').onclick = () => {
      document.getElementById('import-file-input').click();
    };
    document.getElementById('import-file-input').onchange = async (e) => {
      const file = e.target.files[0];
      e.target.value = '';
      if (!file) return;
      try {
        const text = await file.text();
        const parsed = JSON.parse(text);
        const list = Array.isArray(parsed) ? parsed : (parsed.rules || []);
        const res = await api('/api/rules/import', { method: 'POST', body: JSON.stringify({ rules: list }) });
        showToast(`Imported ${res.imported} rule(s)`);
        loadState();
      } catch (err) {
        showToast('Import failed: ' + err.message);
      }
    };

    document.getElementById('clear-logs-btn').onclick = async () => {
      if (!confirm('Clear all activity logs?')) return;
      try {
        await api('/api/logs/clear', { method: 'POST', body: '{}' });
        window._logSig = '';
        showToast('Logs cleared');
        loadState();
      } catch (e) {
        showToast('Error: ' + e.message);
      }
    };

    document.getElementById('meta-urls').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-copy-url]');
      if (btn) copyText(btn.dataset.copyUrl, btn.dataset.copyLabel || 'URL');
    });

    document.getElementById('log-filters').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-f]');
      if (!btn) return;
      logFilter = btn.dataset.f;
      document.querySelectorAll('#log-filters .filter-btn').forEach(b => b.classList.toggle('active', b === btn));
      renderLogs();
    });

    document.getElementById('save-settings-btn').onclick = async () => {
      const msg = document.getElementById('settings-msg');
      msg.textContent = 'Saving...';
      const payload = {
        IG_USER_ID: document.getElementById('s-uid').value.trim(),
        WEBHOOK_VERIFY_TOKEN: document.getElementById('s-verify').value.trim(),
        IG_GRAPH_HOST: document.getElementById('s-host').value.trim(),
        IG_GRAPH_VERSION: document.getElementById('s-ver').value.trim(),
        IG_OWN_USERNAME: document.getElementById('s-own').value.trim(),
      };
      const tok = document.getElementById('s-token').value.trim();
      if (tok) payload.IG_ACCESS_TOKEN = tok;
      const sec = document.getElementById('s-secret').value.trim();
      if (sec) payload.META_APP_SECRET = sec;
      const aid = document.getElementById('s-appid').value.trim();
      if (aid) payload.META_APP_ID = aid;
      const configId = document.getElementById('s-config').value.trim();
      if (configId) payload.META_LOGIN_CONFIG_ID = configId;
      const newPin = document.getElementById('s-pin').value.trim();
      if (newPin) payload.ADMIN_PIN = newPin;
      try {
        await api('/api/settings', { method: 'POST', body: JSON.stringify(payload) });
        if (newPin) {
          PIN = newPin;
          sessionStorage.setItem('srk_igdm_pin', PIN);
          document.getElementById('s-pin').value = '';
        }
        document.getElementById('s-token').value = '';
        document.getElementById('s-secret').value = '';
        msg.textContent = 'Saved';
        showToast('Settings saved');
        await loadState();
      } catch (e) {
        msg.textContent = 'Error: ' + e.message;
      }
    };

    async function loadReels() {
      const st = document.getElementById('reels-status');
      const grid = document.getElementById('reels-grid');
      const group = document.getElementById('group-pairs-chk').checked ? '1' : '0';
      st.textContent = 'Fetching your Instagram Reels...';
      try {
        const res = await api('/api/reels?group=' + group);
        if (!res.items || !res.items.length) {
          st.textContent = 'No Reels/Posts returned by Meta API.';
          grid.classList.add('hidden');
          return;
        }
        st.textContent = `Loaded ${res.items.length} Reel(s). Click one to select:`;
        grid.classList.remove('hidden');
        window._reelItems = res.items;
        grid.innerHTML = res.items.map((m, idx) => {
          const pl = safeUrl(m.permalink);
          const th = safeUrl(m.thumb);
          return `
          <div class="reel-card ${selectedReel.id === m.id ? 'selected' : ''}" data-id="${esc(m.id)}" data-idx="${idx}">
            ${m.pair_count > 1 ? `<div class="tag amber" style="margin-bottom:6px;font-size:0.65rem;">${m.pair_count} LINKED (TRIAL + PUBLIC)</div>` : ''}
            ${th ? `<img class="reel-thumb" src="${esc(th)}" loading="lazy" alt="" />` : '<div class="reel-thumb"></div>'}
            <div class="reel-meta">${esc(m.timestamp)} &bull; ${m.like_count || 0} likes</div>
            <div class="reel-cap">${esc(m.caption || '(No caption)')}</div>
            ${pl ? `<a class="reel-link" href="${esc(pl)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">Open Reel &nearr;</a>` : ''}
            <div class="reel-meta">ID: ${esc(m.id)}</div>
          </div>`;
        }).join('');
        grid.querySelectorAll('.reel-card').forEach(el => {
          el.addEventListener('click', () => {
            const m = window._reelItems[Number(el.dataset.idx)];
            setSelectedReel(m.id, m.caption || m.media_type || '', m.thumb || '', m.permalink || '', m.pair_count || 1);
            showToast('Reel selected');
          });
        });
      } catch (e) {
        st.textContent = 'Could not load Reels: ' + e.message;
        grid.classList.add('hidden');
      }
    }

    document.getElementById('load-reels-btn').onclick = loadReels;
    document.getElementById('group-pairs-chk').onchange = () => {
      if (!document.getElementById('reels-grid').classList.contains('hidden')) loadReels();
    };

    async function doLogin() {
      PIN = document.getElementById('pin-input').value.trim();
      try {
        await loadState();
        sessionStorage.setItem('srk_igdm_pin', PIN);
        document.getElementById('login-err').textContent = '';
        showToast('Dashboard unlocked');
      } catch (e) {
        document.getElementById('login-err').textContent = e.message || 'Invalid PIN. Try again.';
      }
    }
    document.getElementById('login-btn').onclick = doLogin;
    document.getElementById('pin-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') doLogin();
    });

    document.getElementById('add-rule-btn').onclick = async () => {
      const editId = document.getElementById('edit-rule-id').value.trim();
      const keyword = document.getElementById('r-kw').value.trim();
      const media_id = document.getElementById('r-all-reels').checked ? '*' : document.getElementById('r-media').value.trim();
      const dm_text = document.getElementById('r-dm').value.trim();
      const public_reply = document.getElementById('r-pub').value.trim();
      const require_follow = document.getElementById('r-req-follow').checked ? 1 : 0;
      const follow_prompt = document.getElementById('r-follow-prompt').value.trim();
      if (!media_id) { showToast('Select a Reel or enter a Media ID first'); return; }
      if (!keyword || !dm_text) { showToast('Keyword and DM message are required'); return; }

      const body = {
        keyword,
        media_id,
        media_label: selectedReel.id === media_id ? selectedReel.label : '',
        media_thumb: selectedReel.id === media_id ? selectedReel.thumb : '',
        media_permalink: selectedReel.id === media_id ? selectedReel.permalink : '',
        dm_text,
        public_reply,
        require_follow,
        follow_prompt,
      };
      try {
        if (editId) {
          await api('/api/rules/' + editId, { method: 'PATCH', body: JSON.stringify(body) });
          showToast('Rule updated');
        } else {
          await api('/api/rules', { method: 'POST', body: JSON.stringify(body) });
          showToast('Rule saved');
        }
        resetRuleForm();
        loadState();
      } catch (e) {
        showToast('Error: ' + e.message);
      }
    };

    document.getElementById('sim-btn').onclick = async () => {
      const kw = document.getElementById('r-kw').value.trim().split(',')[0].trim() || 'APK';
      const firstMediaId = (document.getElementById('r-media').value.trim().split(',')[0] || '').trim() || 'test_reel_1';
      try {
        const res = await api('/api/simulate', { method: 'POST', body: JSON.stringify({ username: 'viewer_demo', text: kw, media_id: firstMediaId }) });
        if (res.rule_id) lastSimRuleId = res.rule_id;
        document.getElementById('sim-out').textContent = 'Comment Simulation: ' + JSON.stringify(res);
        loadState();
      } catch (e) {
        document.getElementById('sim-out').textContent = 'Error: ' + e.message;
      }
    };

    async function runFollowSim(follows) {
      const rid = lastSimRuleId || (cachedRules[0] && cachedRules[0].id);
      if (!rid) { showToast('Save a rule first to simulate Follow Check'); return; }
      try {
        const res = await api('/api/simulate/follow', { method: 'POST', body: JSON.stringify({ rule_id: rid, follows }) });
        document.getElementById('sim-out').textContent = 'Follow Verify Simulation: ' + JSON.stringify(res);
        loadState();
      } catch (e) {
        document.getElementById('sim-out').textContent = 'Error: ' + e.message;
      }
    }
    document.getElementById('sim-follow-ok-btn').onclick = () => runFollowSim(true);
    document.getElementById('sim-follow-no-btn').onclick = () => runFollowSim(false);

    document.getElementById('refresh-btn').onclick = () => {
      window._logSig = '';
      window._ruleSig = '';
      loadState();
      showToast('Refreshed');
    };

    document.getElementById('connect-btn').onclick = async () => {
      const msg = document.getElementById('connect-msg');
      msg.textContent = 'Opening Facebook / Instagram Login...';
      try {
        const r = await api('/api/connect/url');
        window.location.href = r.url;
      } catch (e) {
        msg.textContent = e.message + (window._redirectUri ? ' | Valid OAuth Redirect URI: ' + window._redirectUri : '');
        if (/App ID|SECRET|CONFIG/i.test(String(e.message))) {
          document.getElementById('settings-drawer').classList.remove('hidden');
          const id = /SECRET/i.test(String(e.message)) ? 's-secret' : (/CONFIG/i.test(String(e.message)) ? 's-config' : 's-appid');
          const f = document.getElementById(id);
          f.scrollIntoView({ behavior: 'smooth', block: 'center' });
          setTimeout(() => f.focus(), 300);
        }
      }
    };

    setInterval(async () => {
      if (!PIN || document.hidden || appPanel.classList.contains('hidden')) return;
      try { await loadState(true); setLive(true); } catch (e) { setLive(false); }
    }, 6000);

    if (PIN) loadState().then(() => setLive(true)).catch(() => {});
  </script>
</body>
</html>
"""
