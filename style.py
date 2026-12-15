"""Оформление «Вики-ЕГЭ» (вариант «Плитки»): CSS и небольшие HTML-вставки.

Здесь нет логики приложения. Streamlit подключается только в inject().
"""

# Цвета плиток предметов: (фон, цвет текста). Для новых предметов палитра
# повторяется по кругу.
SUBJECT_PALETTE = [
    ("#5B4FE9", "#FFFFFF"),  # фиолетовый
    ("#FF9B80", "#2A1410"),  # коралловый
    ("#FFD45E", "#2B2105"),  # жёлтый
    ("#6EE0C6", "#06281F"),  # бирюзовый
    ("#8FB8FF", "#0B1E3F"),  # голубой
    ("#F2A7D8", "#3A0F2C"),  # розовый
    ("#B6E36B", "#1D2A06"),  # салатовый
    ("#FFC48A", "#3A2006"),  # персиковый
]

ICON_PLAY = (
    '<svg width="28" height="28" viewBox="0 0 24 24" fill="#fff" aria-hidden="true">'
    '<path d="M8 5v14l11-7z"/></svg>'
)
ICON_DOC = (
    '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#fff" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M6 3h9l4 4v14H6zM14 3v5h5M9 13h6M9 17h6"/></svg>'
)
ICON_LOGO = (
    '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#fff" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2zM4 19V5M9 8h6"/></svg>'
)

BASE_CSS = """
@import url('https://fonts.googleapis.com/css2?family=Unbounded:wght@500;600&family=Nunito:wght@500;600;700;800&display=swap');

:root {
  --ink: #1B1B3A;
  --muted: #4A4A72;
  --violet: #5B4FE9;
  --violet-dark: #352BA8;
  --violet-soft: #E9E6FF;
  --line: #E4E1FA;
  --bg: #F6F5FF;
}

html, body, .stApp, [data-testid="stAppViewContainer"] {
  background: var(--bg);
  color: var(--ink);
  font-family: 'Nunito', system-ui, sans-serif;
}
.stApp p, .stApp label, .stApp li, .stApp input, .stApp textarea, .stApp button, .stApp a {
  font-family: 'Nunito', system-ui, sans-serif;
}
[data-testid="stMarkdownContainer"], [data-testid="stMarkdownContainer"] div { font-family: 'Nunito', system-ui, sans-serif; }

/* убираем служебные элементы Streamlit */
footer, #MainMenu, [data-testid="stDecoration"], [data-testid="stToolbar"] { display: none !important; }
header[data-testid="stHeader"] { background: transparent; height: 0; }

.block-container {
  max-width: 1180px;
  padding: 28px 24px 64px;
}

/* ---------- шапка и заголовки ---------- */
.wk-logo { display: flex; align-items: center; gap: 12px; margin: 0 0 8px; }
.wk-logo-mark {
  width: 44px; height: 44px; border-radius: 14px; background: var(--violet);
  display: flex; align-items: center; justify-content: center;
}
.wk-logo-word { font-family: 'Unbounded', 'Nunito', system-ui, sans-serif; font-size: 20px; font-weight: 600; }
.wk-h1 { margin-bottom: 8px;
  font-family: 'Unbounded', 'Nunito', system-ui, sans-serif; font-size: clamp(26px, 4vw, 36px);
  line-height: 1.15; font-weight: 600; letter-spacing: -0.02em; margin: 8px 0 8px;
}
.wk-lead { margin: 0 0 24px; font-size: 18px; color: var(--muted); }
.wk-h2 {
  font-family: 'Unbounded', 'Nunito', system-ui, sans-serif; font-size: 22px; font-weight: 600;
  margin: 18px 0 12px; line-height: 1.3;
}
.wk-note { font-size: 14px; color: var(--muted); margin: 4px 0 0; }

/* ---------- пользовательская навигация ---------- */
.wk-auth-nav, .wk-user-nav { display: flex; align-items: center; justify-content: flex-end; gap: 10px; }
.wk-user-nav form { display: inline-flex; margin: 0; }
.wk-user-name { max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 800; }
.wk-user-nav button {
  min-height: 40px; border: 2px solid var(--line); border-radius: 999px;
  background: #fff; color: var(--ink); padding: 0 14px; font-weight: 800; cursor: pointer;
}
.wk-auth-nav a, .wk-user-nav a {
  color: var(--violet-dark); text-decoration: none; font-weight: 800;
  background: #fff; border: 2px solid var(--line); border-radius: 999px; padding: 8px 14px;
  white-space: nowrap;
}
.wk-user-nav b { color: var(--ink); }
.wk-back, .wk-back:visited { display: inline-block; margin-bottom: 8px; color: var(--violet-dark) !important; font-weight: 700; text-decoration: none !important; }
.wk-back:hover { text-decoration: underline !important; }
.wk-rules { margin: 0 0 8px; padding-left: 22px; }
.wk-rules li { margin: 6px 0; line-height: 1.4; }

/* ---------- вкладки ---------- */
[data-testid="stTabs"] [role="tablist"] {
  gap: 8px; padding: 6px; background: #fff; border-radius: 999px; border: 0;
  width: fit-content; max-width: 100%; margin-bottom: 20px; box-shadow: 0 1px 0 var(--line);
}
[data-testid="stTabs"] > div:first-child { border: 0; box-shadow: none; }
[data-testid="stTab"] {
  height: 44px; padding: 0 20px; border-radius: 999px; background: transparent;
  display: flex; align-items: center; color: #3B3B63; cursor: pointer;
}
[data-testid="stTab"] p { font-weight: 700; font-size: 16px; color: #3B3B63; margin: 0; }
[data-testid="stTab"][aria-selected="true"] { background: var(--violet); }
[data-testid="stTab"][aria-selected="true"] p { color: #fff; }
.react-aria-SelectionIndicator { display: none !important; }
div[data-baseweb="tab-highlight"], div[data-baseweb="tab-border"] { display: none; }

/* ---------- плитки предметов ---------- */
div[class*="st-key-tile_"] button {
  min-height: 112px; height: 100%; padding: 18px 20px; border-radius: 20px; border: 0;
  justify-content: flex-start; align-items: stretch; text-align: left;
  transition: transform .12s ease;
}
div[class*="st-key-tile_"] button:hover { transform: translateY(-2px); }
div[class*="st-key-tile_"] button > div, div[class*="st-key-tile_"] button > div > span { width: 100%; display: block; }
div[class*="st-key-tile_"] button div[data-testid="stMarkdownContainer"] {
  display: flex; flex-direction: column; justify-content: space-between;
  min-height: 74px; text-align: left; width: 100%;
}
div[class*="st-key-tile_"] button p { margin: 0; text-align: left; color: inherit; }
div[class*="st-key-tile_"] button p:first-child {
  font-family: 'Unbounded', 'Nunito', system-ui, sans-serif; font-size: 17px; font-weight: 600; line-height: 1.25;
}
div[class*="st-key-tile_"] button p:last-child { font-weight: 700; font-size: 15px; }
div[class*="st-key-tile_"][class*="_sel"] button { outline: 3px solid var(--ink); outline-offset: 3px; }
@media (max-width: 640px) {
  /* 12 предметов на телефоне: по два в ряд и ниже, чтобы до номеров заданий не листать экран за экраном */
  div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-tile_"]) {
    flex-direction: row !important; flex-wrap: wrap !important; gap: 10px !important;
  }
  div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-tile_"]) > div[data-testid="stColumn"] {
    flex: 0 0 calc(50% - 5px) !important; width: calc(50% - 5px) !important; min-width: 0 !important;
  }
  div[class*="st-key-tile_"] button { min-height: 0; height: 112px; padding: 12px 14px; border-radius: 16px; }
  div[class*="st-key-tile_"] button div[data-testid="stMarkdownContainer"] p:first-child { overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
  div[class*="st-key-tile_"] button div[data-testid="stMarkdownContainer"] { min-height: 56px; }
  div[class*="st-key-tile_"] button p:first-child { font-size: 14px; }
  div[class*="st-key-tile_"] button p:last-child { font-size: 12px; }
}

/* ---------- номера заданий и сортировка ---------- */
button[data-variant="pills"] {
  min-width: 48px; min-height: 48px; border-radius: 999px; border: 0; background: #fff;
  box-shadow: 0 1px 0 #DAD6F5; color: var(--ink);
}
button[data-variant="pills"] p { font-weight: 700; font-size: 16px; color: var(--ink); }
button[data-variant="pills"][aria-checked="true"], button[data-variant="pills"][data-selected="true"] { background: var(--ink) !important; box-shadow: none; }
button[data-variant="pills"][aria-checked="true"] p, button[data-variant="pills"][data-selected="true"] p { color: #fff !important; }
[data-testid="stButtonGroup"] div[role="radiogroup"], [data-testid="stButtonGroup"] div[role="group"] { gap: 8px; flex-wrap: wrap; }
button[data-variant="segmented_control"] {
  min-height: 44px; padding: 0 18px; border-radius: 999px; border: 0; background: transparent;
}
button[data-variant="segmented_control"] p { font-weight: 700; font-size: 15px; color: #3B3B63; }
button[data-variant="segmented_control"][aria-checked="true"] { background: var(--violet-soft); }
button[data-variant="segmented_control"][aria-checked="true"] p { color: var(--violet-dark); }
[data-testid="stButtonGroup"] div[role="radiogroup"]:has(button[data-variant="segmented_control"]) {
  background: #fff; border-radius: 999px; padding: 4px; gap: 4px; width: max-content;
  flex-wrap: nowrap; margin-left: auto;
}
div[class*="st-key-task_header"] { margin-top: 18px; }
div[class*="st-key-task_header"] .wk-h2 { margin: 0; }
@media (max-width: 640px) {
  div[class*="st-key-task_header"] [data-testid="stButtonGroup"] div[role="radiogroup"] {
    margin-left: 0;
  }
  .wk-auth-nav, .wk-user-nav {
    justify-content: flex-start; flex-wrap: wrap; gap: 6px;
  }
  .wk-user-name { width: 100%; max-width: none; }
  .wk-user-nav a, .wk-user-nav button {
    min-height: 38px; padding: 7px 10px;
  }
}

/* ---------- карточки материалов ---------- */
div[class*="st-key-card_"] {
  background: #fff; border-radius: 20px; overflow: hidden; gap: 0;
  box-shadow: 0 1px 0 #DAD6F5;
}
.wk-thumb {
  height: 128px; background: var(--violet-soft); position: relative;
  display: flex; align-items: center; justify-content: center;
}
.wk-badge {
  position: absolute; left: 16px; top: 16px; padding: 4px 12px; border-radius: 999px;
  background: #fff; font-weight: 800; font-size: 13px; color: var(--violet-dark);
}
.wk-icon {
  width: 64px; height: 64px; background: var(--violet);
  display: flex; align-items: center; justify-content: center;
}
.wk-icon.video { border-radius: 50%; }
.wk-icon.article { border-radius: 18px; }
div[class*="st-key-body_"] { padding: 20px 20px 20px; gap: 14px; }
div[class*="st-key-thumb_"] { position: relative; }
div[class*="st-key-play_"] {
  position: absolute; z-index: 2; top: 32px; left: calc(50% - 32px);
}
div[class*="st-key-play_"] .stButton button {
  width: 64px; height: 64px; min-height: 64px; padding: 0;
  border: 0 !important; border-radius: 50% !important;
  background: var(--violet) !important; color: #fff !important;
  box-shadow: 0 2px 12px rgba(27, 27, 58, .24);
}
div[class*="st-key-play_"] .stButton button p { font-size: 0 !important; }
div[class*="st-key-play_"] .stButton button span[data-testid="stIconMaterial"] {
  font-size: 28px; color: #fff !important;
}
.wk-title { margin: 0; font-size: 19px; line-height: 1.3; font-weight: 800; color: var(--ink); overflow-wrap: anywhere; }
.wk-desc { margin: 8px 0 0; font-size: 16px; line-height: 1.45; color: var(--muted); overflow-wrap: anywhere; }
div[class*="st-key-acts_"] { margin-top: 8px; flex-wrap: wrap !important; gap: 8px !important; }
/* «Открыть» занимает первую строку, четыре значка делят вторую поровну: влезает и на узком экране */
div[class*="st-key-acts_"] > div:first-child { flex: 1 1 100% !important; }
div[class*="st-key-acts_"] > div:not(:first-child) { flex: 1 1 0 !important; min-width: 52px; }
div[class*="st-key-acts_"] > div:not(:first-child) button { width: 100%; }
.wk-meta { margin: 10px 0 0; font-size: 13px; color: var(--muted); }
.wk-place { margin: 0 0 6px; font-size: 13px; font-weight: 800; color: var(--violet-dark); }

/* ---------- кнопки ---------- */
.stApp .stButton button, .stApp .stFormSubmitButton button,
.stApp [data-testid="stBaseLinkButton-primary"], .stApp [data-testid="stBaseLinkButton-secondary"] {
  min-height: 48px; border-radius: 14px; font-weight: 800; font-size: 16px;
}
.stApp .stButton button[kind="secondary"], .stApp .stFormSubmitButton button[kind="secondary"],
.stApp [data-testid="stBaseLinkButton-secondary"] {
  background: #fff; border: 2px solid var(--line); color: var(--ink);
}
.stApp .stButton button[kind="primary"], .stApp .stFormSubmitButton button[kind="primary"],
.stApp [data-testid="stBaseLinkButton-primary"] { background: var(--violet); border: 0; color: #fff; }
.stApp [data-testid="stBaseLinkButton-primary"] p, .stApp .stButton button[kind="primary"] p { color: #fff; }
div[class*="st-key-tile_"] .stButton button[kind="secondary"] { background: inherit; border: 0; color: inherit; }
/* кнопка-жалоба: остаётся только значок */
div[class*="st-key-rep_"] button p { display: none; }
div[class*="st-key-rep_"] button { min-width: 48px; padding: 0 12px; }

/* ---------- формы и поля ---------- */
[data-testid="stForm"] {
  background: #fff; border: 0; border-radius: 20px; padding: 28px;
  box-shadow: 0 1px 0 #DAD6F5;
}
div[data-baseweb="input"], div[data-baseweb="base-input"], div[data-baseweb="select"] > div, div[data-baseweb="textarea"],
[data-testid="stTextInputRootElement"], [data-testid="stTextAreaRootElement"], [data-testid="stNumberInputContainer"] {
  border-radius: 14px; background: var(--bg); border: 2px solid var(--line);
}
[data-testid="stSelectbox"] [role="group"] {
  border-radius: 14px; background: var(--bg); border: 2px solid var(--line); min-height: 44px;
}
[data-testid="stSelectbox"] [role="group"]:focus-within { border-color: var(--violet); }
[data-testid="stSelectbox"] input { background: transparent; color: var(--ink); border: 0; }
div[data-baseweb="input"] input, div[data-baseweb="base-input"] input, div[data-baseweb="textarea"] textarea,
[data-testid="stTextInputRootElement"] input, [data-testid="stTextAreaRootElement"] textarea {
  background: transparent; color: var(--ink);
}
div[data-baseweb="input"]:focus-within, div[data-baseweb="textarea"]:focus-within,
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stTextAreaRootElement"]:focus-within { border-color: var(--violet); }
.stApp label p { font-weight: 700; }

/* ---------- администратор ---------- */
div[class*="st-key-pend_"], div[class*="st-key-rcard_"], div[class*="st-key-login_"], div[class*="st-key-editbox"] {
  background: #fff; border-radius: 20px; padding: 20px 22px; box-shadow: 0 1px 0 #DAD6F5;
}
div[class*="st-key-login_"] { max-width: 420px; }
[data-testid="stAlert"] { border-radius: 14px; }
.wk-pill {
  display: inline-block; padding: 2px 12px; border-radius: 999px; background: var(--violet-soft);
  color: var(--violet-dark); font-weight: 800; font-size: 13px; margin-right: 8px;
}
"""


def subject_css(subjects):
    """CSS с цветами плиток: по одному правилу на предмет."""
    parts = []
    for i, _name in enumerate(subjects):
        bg, fg = SUBJECT_PALETTE[i % len(SUBJECT_PALETTE)]
        parts.append(
            f'div[class*="st-key-tile_{i}_"] button, '
            f'div[class*="st-key-tile_{i}_"] .stButton button[kind="secondary"] '
            f'{{ background: {bg}; color: {fg}; }}'
            f'div[class*="st-key-tile_{i}_"] button p {{ color: {fg}; }}'
        )
    return "\n".join(parts)


def inject(st, subjects):
    """Подключает оформление на страницу."""
    st.markdown(f"<style>{BASE_CSS}\n{subject_css(subjects)}</style>", unsafe_allow_html=True)


def plural(n, one, few, many):
    """Русское склонение: 1 задание, 2 задания, 5 заданий."""
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return many
    if n % 10 == 1:
        return one
    if 2 <= n % 10 <= 4:
        return few
    return many
