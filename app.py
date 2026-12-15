"""Вики-ЕГЭ: каталог учебных материалов, который пополняют сами пользователи.

Запуск:  streamlit run app.py
"""
import html
import re

import streamlit as st

import db
import style
from video import video_info, video_thumbnail_html

SUBJECTS = db.SUBJECTS
SUBJECT_NAMES = list(SUBJECTS)
SORT_OPTIONS = ["По оценке", "Сначала новые"]
TYPE_OPTIONS = list(db.MATERIAL_TYPE_FILTERS)
TYPE_FILTER_TO_KIND = {
    "Все материалы": "all",
    "Видео": "видео",
    "Статьи": "статья",
    "Ссылки": "ссылка",
}
CARDS_PER_ROW = 3


st.set_page_config(page_title="Вики-ЕГЭ", page_icon="📚", layout="wide")

@st.cache_resource
def setup():
    """Создаёт базу данных один раз при запуске сайта."""
    db.init_db()
    db.ensure_default_catalog()
    return True


setup()
style.inject(st, SUBJECT_NAMES)

SESSION_COOKIE = "wiki_ege_session"
CSRF_COOKIE = "wiki_ege_csrf"


def _cookie_or_fallback(cookie_name, fallback_key):
    """Cookie запроса (если это строка) либо тестовое значение из session_state."""
    try:
        cookie = st.context.cookies.get(cookie_name)
    except AttributeError:
        cookie = None
    if isinstance(cookie, str) and cookie:
        return cookie
    return st.session_state.get(fallback_key)


def current_session_id():
    return _cookie_or_fallback(SESSION_COOKIE, "prototype_session_id")


def current_csrf_token():
    return _cookie_or_fallback(CSRF_COOKIE, "prototype_csrf_token")


def current_identity():
    session_id = current_session_id()
    if not session_id:
        return None
    return db.get_session(session_id, csrf_token=current_csrf_token())


CURRENT_IDENTITY = current_identity()
st.session_state["is_admin"] = bool(
    CURRENT_IDENTITY and CURRENT_IDENTITY["role"] == "admin"
)
st.session_state["is_user"] = bool(CURRENT_IDENTITY)

if st.session_state.get("subject") not in SUBJECTS:
    st.session_state["subject"] = SUBJECT_NAMES[0]


def esc(text):
    """Экранирует символы Markdown, чтобы чужой текст не ломал вёрстку."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|>~<$])", r"\\\1", text)


def h(text):
    """Экранирует текст для вставки в HTML."""
    return html.escape(str(text), quote=True)


def play_video(material_id):
    st.session_state["playing_video_id"] = material_id
    if CURRENT_IDENTITY:
        db.record_view(CURRENT_IDENTITY["id"], material_id)


# ---------- действия кнопок ----------
def on_like(material_id):
    """Лайк работает как переключатель: повторное нажатие снимает лайк."""
    if not CURRENT_IDENTITY:
        st.toast("Для оценки необходимо войти.")
        return
    session_id, csrf = current_session_id(), current_csrf_token()
    if not db.like(material_id, session_id=session_id, csrf_token=csrf):
        db.unlike(material_id, session_id=session_id, csrf_token=csrf)


def on_report(material_id):
    if not CURRENT_IDENTITY:
        st.toast("Для жалобы необходимо войти.")
        return
    accepted = db.report(
        material_id, session_id=current_session_id(), csrf_token=current_csrf_token()
    )
    st.toast("Спасибо! Мы проверим ссылку." if accepted else "Жалоба уже отправлена.")


def on_favorite(material_id, saved):
    if not CURRENT_IDENTITY:
        st.toast("Чтобы сохранять материалы, войдите в аккаунт.")
        return
    if saved:
        db.remove_favorite(CURRENT_IDENTITY["id"], material_id)
        st.toast("Убрано из избранного.")
    else:
        db.add_favorite(CURRENT_IDENTITY["id"], material_id)
        st.toast("Добавлено в избранное.")


def on_studied(material_id, studied):
    if not CURRENT_IDENTITY:
        st.toast("Чтобы отмечать изученное, войдите в аккаунт.")
        return
    if studied:
        db.unmark_studied(CURRENT_IDENTITY["id"], material_id)
    else:
        db.mark_studied(CURRENT_IDENTITY["id"], material_id)


def on_mark_task_mastered(subject, task_no):
    if not CURRENT_IDENTITY:
        return
    ok, _ = db.set_task_status(CURRENT_IDENTITY["id"], subject, task_no, "mastered")
    st.toast("Задание отмечено как усвоенное." if ok else "Не удалось обновить задание.")


def go_to_task(subject, task_no):
    """Из результатов поиска — в нужное задание: сбрасывает запрос и выбирает предмет и номер."""
    st.session_state["subject"] = subject
    st.session_state[f"task_{subject}"] = task_no
    st.session_state[f"last_task_{subject}"] = task_no
    st.session_state["catalog_search"] = ""


def show_more_results():
    st.session_state["search_limit"] = st.session_state.get("search_limit", db.SEARCH_PAGE_SIZE) + db.SEARCH_PAGE_SIZE


def pick_subject(name):
    st.session_state["subject"] = name


# ---------- редактирование (администратор) ----------
EDIT_FIELDS = ("e_subj", "e_task", "e_kind", "e_title", "e_url", "e_desc")


def _clear_edit_fields(material_id):
    """Убирает сохранённые значения полей формы, чтобы при следующем открытии
    она заполнялась свежими данными из базы, а не старыми из session_state."""
    for suffix in EDIT_FIELDS:
        st.session_state.pop(f"{suffix}_{material_id}", None)


def start_edit(material_id):
    """Открывает форму редактирования материала."""
    _clear_edit_fields(material_id)
    st.session_state["editing_id"] = material_id


def on_delete(material_id):
    """Удаляет материал по команде администратора."""
    db.delete_material(
        material_id,
        session_id=current_session_id(),
        csrf_token=current_csrf_token(),
    )
    if st.session_state.get("editing_id") == material_id:
        _clear_edit_fields(material_id)
        st.session_state["editing_id"] = None
    st.session_state["confirm_delete_id"] = None
    st.toast("Материал удалён.")


def request_delete(material_id):
    st.session_state["confirm_delete_id"] = material_id


def cancel_delete():
    st.session_state["confirm_delete_id"] = None


def material_edit_form(m):
    """Форма правки материала администратором. m — строка из базы (sqlite3.Row)."""
    if st.session_state.get("editing_id") != m["id"]:
        return
    with st.form(f"edit_form_{m['id']}"):
        e_subj = st.selectbox(
            "Предмет", list(SUBJECTS), key=f"e_subj_{m['id']}",
            index=list(SUBJECTS).index(m["subject"]) if m["subject"] in SUBJECTS else 0)
        e_kind = st.radio(
            "Тип материала", list(db.KINDS), horizontal=True,
            key=f"e_kind_{m['id']}",
            index=list(db.KINDS).index(m["kind"]) if m["kind"] in db.KINDS else 0)
        e_task = st.number_input(
            "Номер задания", min_value=1, max_value=SUBJECTS[e_subj],
            value=int(m["task_no"]), step=1, key=f"e_task_{m['id']}")
        e_title = st.text_input("Название", value=m["title"], max_chars=120,
                                key=f"e_title_{m['id']}")
        e_url = st.text_input("Ссылка", value=m["url"], key=f"e_url_{m['id']}")
        e_desc = st.text_area("Короткое описание (необязательно)",
                              value=m["description"] or "", max_chars=300,
                              key=f"e_desc_{m['id']}")
        saved = st.form_submit_button("Сохранить изменения", type="primary",
                                      icon=":material/save:", key=f"save_{m['id']}")
    if saved:
        ok, message = db.update_material(m["id"], e_subj, int(e_task),
                                         e_title, e_url, e_desc, e_kind,
                                         session_id=current_session_id(),
                                         csrf_token=current_csrf_token())
        if ok:
            st.session_state["editing_id"] = None
            _clear_edit_fields(m["id"])
        st.session_state["edit_msg"] = (ok, message)
        st.rerun()
    if st.button("Отмена", key=f"cancel_{m['id']}"):
        _clear_edit_fields(m["id"])
        st.session_state["editing_id"] = None
        st.rerun()


# ---------- шапка ----------
def header():
    left, right = st.columns([3, 3], vertical_alignment="center")
    with left:
        st.markdown(
        f'<div class="wk-logo"><div class="wk-logo-mark">{style.ICON_LOGO}</div>'
        '<div class="wk-logo-word">Вики-ЕГЭ</div></div>',
        unsafe_allow_html=True,
        )
    with right:
        if CURRENT_IDENTITY:
            st.markdown(
                '<div class="wk-user-nav">'
                f'<span class="wk-user-name">{h(CURRENT_IDENTITY["login"])}</span>'
                + ('<a href="/admin">Админ-панель</a>' if st.session_state.get("is_admin") else "")
                + '<a href="/auth/profile">Кабинет</a>'
                '<form method="post" action="/auth/logout">'
                f'<input type="hidden" name="_csrf" value="{h(current_csrf_token() or "")}">'
                '<button type="submit">Выйти</button>'
                '</form></div>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div class="wk-auth-nav">'
                '<a href="/auth/login">Войти</a>'
                '<a href="/auth/register">Регистрация</a>'
                '</div>',
                unsafe_allow_html=True,
            )


# ---------- вкладка «Каталог» ----------
def subject_tiles():
    """Цветные плитки выбора предмета, по четыре в ряд."""
    current = st.session_state["subject"]
    totals = db.count_by_subject()
    per_row = 4
    columns = []
    for start in range(0, len(SUBJECT_NAMES), per_row):
        columns.extend(st.columns(per_row))
    for i, (col, name) in enumerate(zip(columns, SUBJECT_NAMES)):
        tasks = SUBJECTS[name]
        caption = f"{tasks} {style.plural(tasks, 'задание', 'задания', 'заданий')}"
        n = totals.get(name, 0)
        if n:
            caption += f" · {n} {style.plural(n, 'материал', 'материала', 'материалов')}"
        state = "sel" if name == current else "idle"
        with col, st.container(key=f"tile_{i}_{state}"):
            st.button(
                f"{name}\n\n{caption}",
                key=f"subj_{i}",
                on_click=pick_subject,
                args=(name,),
                width="stretch",
            )


def material_card(m, liked=False, saved=False, studied=False, show_place=False):
    """Карточка одного материала в каталоге."""
    is_admin = st.session_state.get("is_admin")
    video = m["kind"] == "видео"
    with st.container(key=f"card_{m['id']}"):
        if video:
            with st.container(key=f"thumb_{m['id']}"):
                st.html(
                    video_thumbnail_html(m["url"], m["title"]),
                    width="stretch",
                )
                st.button(
                    "Воспроизвести",
                    key=f"play_{m['id']}",
                    icon=":material/play_arrow:",
                    help="Воспроизвести видео",
                    on_click=play_video,
                    args=(m["id"],),
                )
        else:
            st.markdown(
                '<div class="wk-thumb">'
                f'<span class="wk-badge">{h(m["kind"].capitalize())}</span>'
                f'<div class="wk-icon article">{style.ICON_DOC}</div></div>',
                unsafe_allow_html=True,
            )
        with st.container(key=f"body_{m['id']}"):
            desc = f'<p class="wk-desc">{h(m["description"])}</p>' if m["description"] else ""
            place = (
                f'<p class="wk-place">{h(m["subject"])} · задание {int(m["task_no"])}</p>'
                if show_place else ""
            )
            st.markdown(
                f'{place}<div class="wk-title" role="heading" aria-level="3">{h(m["title"])}</div>{desc}'
                f'<p class="wk-meta">Добавлено: {h(m["added_at"])}</p>',
                unsafe_allow_html=True,
            )
            if show_place:
                st.button(
                    "Перейти к заданию", key=f"goto_{m['id']}", icon=":material/arrow_forward:",
                    on_click=go_to_task, args=(m["subject"], m["task_no"]), width="stretch",
                )
            with st.container(horizontal=True, key=f"acts_{m['id']}"):
                st.link_button(
                    "Открыть", f"/go/{m['id']}", type="primary",
                    icon=":material/open_in_new:", width="stretch",
                )
                st.button(
                    f"{m['likes']}",
                    key=f"like_{m['id']}",
                    icon=":material/thumb_up:",
                    type="primary" if liked else "secondary",
                    help="Убрать лайк" if liked else "Полезный материал",
                    on_click=on_like,
                    args=(m["id"],),
                )
                st.button(
                    "",
                    key=f"fav_{m['id']}",
                    icon=":material/star:" if saved else ":material/star_outline:",
                    type="primary" if saved else "secondary",
                    help="Убрать из избранного" if saved else "Сохранить в избранное",
                    on_click=on_favorite,
                    args=(m["id"], saved),
                )
                st.button(
                    "",
                    key=f"studied_{m['id']}",
                    icon=":material/check_circle:",
                    type="primary" if studied else "secondary",
                    help="Убрать отметку «Изучил»" if studied else "Изучил",
                    on_click=on_studied,
                    args=(m["id"], studied),
                )
                st.button(
                    "Пожаловаться",
                    key=f"rep_{m['id']}",
                    icon=":material/flag:",
                    help="Сообщить о неработающей или некорректной ссылке",
                    on_click=on_report,
                    args=(m["id"],),
                )
            if is_admin:
                with st.container(horizontal=True, key=f"admacts_{m['id']}"):
                    st.button(
                        "Править", key=f"aedit_{m['id']}", icon=":material/edit:",
                        on_click=start_edit, args=(m["id"],), width="stretch",
                    )
                    st.button(
                        "Удалить", key=f"adel_{m['id']}", icon=":material/delete:",
                        on_click=request_delete, args=(m["id"],), width="stretch",
                    )
                if st.session_state.get("confirm_delete_id") == m["id"]:
                    st.warning("Удалить материал без возможности восстановления?")
                    with st.container(horizontal=True):
                        st.button(
                            "Подтвердить удаление", key=f"confirm_delete_{m['id']}",
                            type="primary", on_click=on_delete, args=(m["id"],),
                        )
                        st.button("Отмена", key=f"cancel_delete_{m['id']}",
                                  on_click=cancel_delete)
        if video and st.session_state.get("playing_video_id") == m["id"]:
            info = video_info(m["url"])
            if info:
                st.iframe(
                    info["embed_url"],
                    height=315,
                    tab_index=0,
                    alt=f"Видео: {m['title']}",
                )
            else:
                st.info("Это видео нельзя встроить. Откройте его на исходном сайте.")
                st.link_button(
                    "Открыть на исходном сайте",
                    m["url"],
                    icon=":material/open_in_new:",
                    width="stretch",
                )


def resume_block():
    """«Продолжить»: последние открытые материалы и дни до экзамена (только для вошедших)."""
    if not CURRENT_IDENTITY:
        return
    recent = db.get_history(CURRENT_IDENTITY["id"], limit=4)
    exam = db.get_exam(CURRENT_IDENTITY["id"])
    if not recent and not exam:
        return
    parts = []
    if exam and exam["days_left"] >= 0:
        parts.append(f'<p class="wk-lead"><b>До экзамена: {int(exam["days_left"])} дн.</b></p>')
    if recent:
        links = "".join(
            f'<li><a href="/go/{int(m["id"])}" target="_blank" rel="noopener noreferrer">{h(m["title"])}</a>'
            f' <span style="opacity:.7">· {h(m["subject"])}, задание {int(m["task_no"])}</span></li>'
            for m in recent
        )
        parts.append(f'<div class="wk-h2" role="heading" aria-level="2">Продолжить</div><ul>{links}</ul>')
    st.markdown("".join(parts), unsafe_allow_html=True)


def filter_header(title_html):
    """Заголовок раздела с общими фильтрами типа и сортировки. Возвращает (тип, порядок)."""
    with st.container(key="task_header"):
        head_l, head_c, head_r = st.columns([2, 3, 2], vertical_alignment="center")
        head_l.markdown(
            f'<div class="wk-h2" role="heading" aria-level="2">{title_html}</div>',
            unsafe_allow_html=True,
        )
        with head_c:
            type_label = st.segmented_control(
                "Тип материала", TYPE_OPTIONS, default=TYPE_OPTIONS[0],
                key="material_type", label_visibility="collapsed",
            ) or TYPE_OPTIONS[0]
        with head_r:
            sort_label = st.segmented_control(
                "Сортировка", SORT_OPTIONS, default=SORT_OPTIONS[0],
                key="sort", label_visibility="collapsed",
            ) or SORT_OPTIONS[0]
    return type_label, ("likes" if sort_label == SORT_OPTIONS[0] else "date")


def render_cards(materials, show_place=False):
    """Сетка карточек с лайками, избранным и «Изучил» текущего пользователя."""
    if st.session_state.get("is_admin"):
        for m in materials:
            if st.session_state.get("editing_id") == m["id"]:
                with st.container(key="editbox"):
                    st.markdown(f'<div class="wk-title" role="heading" aria-level="3">Редактирование: {h(m["title"])}</div>',
                                unsafe_allow_html=True)
                    material_edit_form(m)
        msg = st.session_state.pop("edit_msg", None)
        if msg:
            (st.success if msg[0] else st.error)(msg[1])

    liked, saved, studied_ids = set(), set(), set()
    if CURRENT_IDENTITY:
        ids = [m["id"] for m in materials]
        liked, saved = db.user_material_flags(CURRENT_IDENTITY["id"], ids)
        studied_ids = db.get_studied_ids(CURRENT_IDENTITY["id"], ids)
    for start in range(0, len(materials), CARDS_PER_ROW):
        row = materials[start:start + CARDS_PER_ROW]
        for col, m in zip(st.columns(CARDS_PER_ROW), row):
            with col:
                material_card(m, m["id"] in liked, m["id"] in saved, m["id"] in studied_ids, show_place)


def search_page(search_text, subject, order, kind, limit):
    """Первые limit результатов поиска. db.search_materials отдаёт не больше
    SEARCH_MAX_PAGE_SIZE за раз, поэтому длинную выдачу добираем страницами по offset."""
    materials, total = [], 0
    while len(materials) < limit:
        page, total = db.search_materials(
            search_text, subject, order, kind,
            limit=min(db.SEARCH_MAX_PAGE_SIZE, limit - len(materials)), offset=len(materials),
        )
        if not page:
            break
        materials.extend(page)
    return materials, total


def search_results(search_text):
    """Общий поиск по всем предметам и заданиям с необязательным сужением по предмету."""
    subject_label = st.pills(
        "Предмет", ["Все предметы", *SUBJECTS], default="Все предметы",
        key="search_subject", label_visibility="collapsed",
    ) or "Все предметы"
    subject_filter = None if subject_label == "Все предметы" else subject_label
    type_label, order = filter_header("Результаты поиска")

    signature = (search_text, subject_filter, type_label, order)
    if st.session_state.get("search_signature") != signature:
        st.session_state["search_signature"] = signature
        st.session_state["search_limit"] = db.SEARCH_PAGE_SIZE
    limit = st.session_state.get("search_limit", db.SEARCH_PAGE_SIZE)

    materials, total = search_page(search_text, subject_filter, order,
                                   TYPE_FILTER_TO_KIND[type_label], limit)
    if not materials:
        where = f" по предмету «{subject_filter}»" if subject_filter else ""
        st.info(
            f"По запросу «{esc(search_text)}»{where} ничего не найдено. "
            "Попробуйте другие слова, другой тип материала или все предметы."
        )
        return
    st.markdown(
        f'<p class="wk-note">Найдено: {total}. Показано: {len(materials)}.</p>',
        unsafe_allow_html=True,
    )
    render_cards(materials, show_place=True)
    if total > len(materials):
        st.button(
            f"Показать ещё ({total - len(materials)})", key="search_more",
            icon=":material/expand_more:", on_click=show_more_results, width="stretch",
        )


def catalog_tab():
    st.markdown(
        '<div class="wk-h1" role="heading" aria-level="1">Что учим сегодня?</div>'
        '<p class="wk-lead">Найдите материал поиском или выберите предмет и номер задания. '
        'Материалы добавляют такие же ученики.</p>',
        unsafe_allow_html=True,
    )
    resume_block()
    search_text = st.text_input(
        "Поиск по всем материалам",
        key="catalog_search",
        max_chars=db.SEARCH_MAX_LENGTH,
        placeholder="Поиск по названию и описанию среди всех предметов и заданий",
        icon=":material/search:",
        label_visibility="collapsed",
    ).strip()
    if search_text:
        search_results(search_text)
        return

    subject_tiles()
    subject = st.session_state["subject"]
    counts = db.count_by_task(subject)

    st.write("")
    pills_key = f"task_{subject}"
    task_no = st.pills(
        "Номер задания",
        list(range(1, SUBJECTS[subject] + 1)),
        default=1,
        key=pills_key,
        label_visibility="collapsed",
    )
    if task_no is None:  # повторный клик снимает выбор: возвращаем последнее значение
        task_no = st.session_state.get(f"last_{pills_key}", 1)
    st.session_state[f"last_{pills_key}"] = task_no
    if counts:
        filled = ", ".join(f"{n} ({counts[n]})" for n in sorted(counts))
        st.markdown(f'<p class="wk-note">Есть материалы в заданиях: {h(filled)}</p>',
                    unsafe_allow_html=True)

    type_label, order = filter_header(f"Задание {task_no} · {h(subject)}")

    if (
        CURRENT_IDENTITY
        and db.get_task_statuses(CURRENT_IDENTITY["id"]).get((subject, task_no)) != "mastered"
        and db.task_fully_studied(CURRENT_IDENTITY["id"], subject, task_no)
    ):
        with st.container(key="mastered_hint"):
            st.info(f"Все материалы задания {task_no} изучены. Отметить задание как усвоенное?")
            st.button(
                "Да, задание усвоено", key="mark_mastered", type="primary",
                icon=":material/task_alt:", on_click=on_mark_task_mastered, args=(subject, task_no),
            )

    materials = db.get_materials(subject, task_no, order, TYPE_FILTER_TO_KIND[type_label])
    if not materials:
        st.info(
            f"В задании {task_no} по предмету «{subject}» пока нет материалов. "
            "Вы можете предложить первый на вкладке «Добавить материал»."
        )
        return
    render_cards(materials)


# ---------- вкладка «Добавить материал» ----------
def add_tab():
    st.markdown(
        '<div class="wk-h1" role="heading" aria-level="1">Добавить материал</div>'
        '<p class="wk-lead">Нашли полезное видео, статью или сборник задач? Добавьте ссылку, '
        'и после проверки её увидят все.</p>',
        unsafe_allow_html=True,
    )
    rules_block()
    with st.form("add_form"):
        subject = st.selectbox("Предмет", list(SUBJECTS))
        task_no = st.number_input("Номер задания", min_value=1, max_value=SUBJECTS[subject],
                                  value=1, step=1)
        kind = st.radio("Тип материала", list(db.KINDS), horizontal=True)
        title = st.text_input("Название материала *", max_chars=120,
                              placeholder="Например: Задание 27 — разбор сочинения по критериям")
        url = st.text_input("Ссылка *", placeholder="https://...")
        is_collection = st.checkbox(
            "Это сборник задач на несколько заданий",
            help="Отметьте, если по ссылке подборка на много номеров. Укажите первое подходящее "
                 "задание, а в описании перечислите все номера.",
        )
        description = st.text_area(
            f"Описание * (от {db.RULES_DESCRIPTION_MIN} символов)", max_chars=300,
            placeholder="Что внутри, кому пригодится, плюсы и минусы. Например: «Короткий разбор всех "
                        "типов задания 5, удобно повторить перед пробником; теории мало».",
        )
        rules_accepted = st.checkbox("Материал соответствует правилам сайта *")
        submitted = st.form_submit_button(
            "Отправить на проверку",
            type="primary",
            width="stretch",
        )

    if submitted:
        if not CURRENT_IDENTITY:
            st.error("Для добавления материала необходимо войти.")
        else:
            ok, message = db.add_material(
                subject, int(task_no), title, url, description, kind,
                session_id=current_session_id(),
                csrf_token=current_csrf_token(),
                rules_accepted=rules_accepted,
                is_collection=is_collection,
            )
            if ok:
                st.success(message)
            else:
                st.error("  \n".join(f"• {line}" for line in message.split("\n")))


def rules_block(expanded=False, title="Правила добавления материалов"):
    with st.expander(title, expanded=expanded):
        items = "".join(
            f'<li><b>{h(name)}.</b> {h(text)}</li>' for name, text in db.RULES
        )
        st.markdown(
            f'<ol class="wk-rules">{items}</ol><p class="wk-note">{h(db.RULES_MODERATION)}</p>',
            unsafe_allow_html=True,
        )


# ---------- админ-панель (отдельная страница /?panel=admin, вход через /admin) ----------
def admin_panel():
    st.markdown(
        '<a class="wk-back" href="/">← В каталог</a>'
        '<div class="wk-h1" role="heading" aria-level="1">Админ-панель</div>'
        '<p class="wk-lead">Проверка новых материалов и жалоб.</p>',
        unsafe_allow_html=True,
    )
    if not st.session_state.get("is_admin"):
        st.error("Админ-панель доступна только администраторам.")
        return

    rules_block(title="Правила сайта — по ним проверяем материалы")
    msg = st.session_state.pop("edit_msg", None)
    if msg:
        (st.success if msg[0] else st.error)(msg[1])

    try:
        counters = db.get_admin_counters(
            session_id=current_session_id(), csrf_token=current_csrf_token()
        )
    except PermissionError:
        st.error("Недостаточно прав.")
        return
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("На проверке", counters["pending"])
    c2.metric("С жалобами", counters["reported"])
    c3.metric("Опубликовано", counters["approved"])
    c4.metric("Пользователей", counters["users"])

    st.markdown('<div class="wk-h2" role="heading" aria-level="2">Очередь проверки</div>', unsafe_allow_html=True)
    pending = db.get_pending(
        session_id=current_session_id(),
        csrf_token=current_csrf_token(),
    )
    if not pending:
        st.info("Новых материалов нет.")
    for m in pending:
        with st.container(key=f"pend_{m['id']}"):
            st.markdown(
                f'<span class="wk-pill">{h(m["kind"])}</span>'
                f'<span class="wk-note">{h(m["subject"])}, задание {m["task_no"]}</span>'
                f'<div class="wk-title" role="heading" aria-level="3">{h(m["title"])}</div>'
                + (f'<p class="wk-desc">{h(m["description"])}</p>' if m["description"] else "")
                + (f'<p class="wk-meta">Жалоб: {m["reports"]}</p>' if m["reports"] else ""),
                unsafe_allow_html=True,
            )
            st.link_button("Проверить ссылку", m["url"], icon=":material/open_in_new:")
            c1, c2, c3 = st.columns(3)
            c1.button("Одобрить", key=f"ok_{m['id']}", type="primary",
                      icon=":material/check:", on_click=db.approve,
                      args=(m["id"], None, current_session_id(), current_csrf_token()),
                      width="stretch")
            c2.button("Отклонить", key=f"no_{m['id']}", icon=":material/close:",
                      on_click=db.reject,
                      args=(m["id"], None, current_session_id(), current_csrf_token()),
                      width="stretch")
            c3.button("Редактировать", key=f"edit_{m['id']}", icon=":material/edit:",
                      on_click=start_edit, args=(m["id"],), width="stretch")
            material_edit_form(m)

    st.write("")
    st.markdown('<div class="wk-h2" role="heading" aria-level="2">Жалобы на опубликованные материалы</div>',
                unsafe_allow_html=True)
    reported = db.get_reported(
        session_id=current_session_id(),
        csrf_token=current_csrf_token(),
    )
    if not reported:
        st.info("Жалоб нет.")
    for m in reported:
        with st.container(key=f"rcard_{m['id']}"):
            st.markdown(
                f'<div class="wk-title" role="heading" aria-level="3">{h(m["title"])}</div>'
                f'<p class="wk-meta">{h(m["subject"])}, задание {m["task_no"]} · '
                f'жалоб: {m["reports"]}</p>',
                unsafe_allow_html=True,
            )
            st.link_button("Проверить ссылку", m["url"], icon=":material/open_in_new:")
            c1, c2 = st.columns(2)
            c1.button("Оставить", key=f"keep_{m['id']}", type="primary",
                          on_click=db.approve,
                          args=(m["id"], None, current_session_id(), current_csrf_token()),
                          width="stretch")
            c2.button("Скрыть", key=f"hide_{m['id']}",
                          on_click=db.reject,
                          args=(m["id"], None, current_session_id(), current_csrf_token()),
                          width="stretch")


# ---------- страница ----------
header()
if st.query_params.get("panel") == "admin" and st.session_state.get("is_admin"):
    admin_panel()
else:
    if st.query_params.get("panel") == "admin":
        # Гость или обычный пользователь: панель не показываем и не выдаём, что в ней.
        st.info("Админ-панель доступна только администраторам. Войти: /admin")
    tab_catalog, tab_add = st.tabs(["Каталог", "Добавить материал"])
    with tab_catalog:
        catalog_tab()
    with tab_add:
        add_tab()
