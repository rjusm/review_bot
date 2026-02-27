import logging
from datetime import date
from aiogram import Router, F, Bot
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
)

from config import Config
from services.user_service import get_or_create_user, get_reviewers_for_stack, is_admin
from services.stack_service import get_all_stacks, get_stack
from services.review_service import (
    create_review_request, assign_reviewer,
    get_review_request, get_assignments,
    set_group_message_id, get_open_reviews_for_author, close_review,
    get_reviews_by_release_date, get_all_release_dates_with_reviews
)
from services.release_service import (
    get_upcoming_dates_for_stack, format_release_date, days_until
)
from services.formatters import format_review_card, format_reviewer_notification

logger = logging.getLogger(__name__)
router = Router()
config = Config()


class ReviewStates(StatesGroup):
    choose_stack = State()
    enter_pr_url = State()
    enter_description = State()
    choose_release_date = State()
    choose_reviewers = State()


class ReviewByDateStates(StatesGroup):
    choose_date = State()
    choose_stats_date = State()


# ─── Навигационное меню (reply keyboard) ────────────────────────────────────

async def get_main_nav_kb(user_id: int) -> ReplyKeyboardMarkup:
    """Строим навигацию динамически — кнопка /admin только для админов."""
    admin = await is_admin(user_id)
    rows = [
        [KeyboardButton(text="🔍 Создать ревью"), KeyboardButton(text="📋 Мои ревью")],
        [KeyboardButton(text="📬 Я ревьюер"), KeyboardButton(text="📅 Список к дате")],
        [KeyboardButton(text="📊 Статистика к дате")],
    ]
    if admin:
        rows.append([KeyboardButton(text="⚙️ Админ")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def make_reviewer_action_kb(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Approve", callback_data=f"approve:{request_id}"),
        InlineKeyboardButton(text="🔄 Request Changes", callback_data=f"changes:{request_id}"),
        InlineKeyboardButton(text="❌ Decline", callback_data=f"decline:{request_id}"),
    ]])


# ─── /start и /review ─────────────────────────────────────────────────────────

@router.message(Command("start"))
async def cmd_start(message: Message):
    await get_or_create_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name
    )
    nav_kb = await get_main_nav_kb(message.from_user.id)
    await message.answer(
        "👋 Привет! Я бот для управления код-ревью.\n\n"
        "Используй кнопки меню ниже:",
        reply_markup=nav_kb
    )


# ─── Обработка кнопок навигации ──────────────────────────────────────────────

@router.message(F.text == "🔍 Создать ревью")
async def nav_create_review(message: Message, state: FSMContext):
    await get_or_create_user(
        message.from_user.id, message.from_user.username, message.from_user.full_name
    )
    await _start_review_flow(message, state, message.from_user.id)


@router.message(F.text == "📋 Мои ревью")
async def nav_my_reviews(message: Message):
    await _show_my_reviews(message, message.from_user.id)


@router.message(F.text == "📬 Я ревьюер")
async def nav_my_jobs(message: Message):
    from handlers.reviewer import _get_pending_for_reviewer
    assignments = await _get_pending_for_reviewer(message.from_user.id)
    if not assignments:
        await message.answer("У тебя нет ожидающих ревью ✅")
        return
    text = "📬 <b>Ожидают твоего ревью:</b>\n\n"
    buttons = []
    for a in assignments:
        author = f"@{a['author_username']}" if a["author_username"] else a["author_name"]
        text += f"#{a['request_id']} — {a['stack_name']} от {author}\n{a['pr_url']}\n\n"
        buttons.append([
            InlineKeyboardButton(text=f"✅ #{a['request_id']}", callback_data=f"approve:{a['request_id']}"),
            InlineKeyboardButton(text=f"🔄 #{a['request_id']}", callback_data=f"changes:{a['request_id']}"),
            InlineKeyboardButton(text=f"❌ #{a['request_id']}", callback_data=f"decline:{a['request_id']}"),
        ])
    await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML")


@router.message(F.text == "⚙️ Админ")
async def nav_admin(message: Message):
    from services.user_service import is_admin as _is_admin
    if not await _is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return
    # Отправляем как команду — вызываем обработчик из admin.py
    await message.answer("Используй /admin для открытия панели администратора.")


@router.message(F.text == "📅 Список к дате")
async def nav_reviews_by_date(message: Message, state: FSMContext):
    await _show_date_picker_for_reviews(message, state)


@router.message(F.text == "📊 Статистика к дате")
async def nav_stats_by_date(message: Message, state: FSMContext):
    await _show_date_picker_for_stats(message, state)


@router.message(Command("review"))
async def cmd_review(message: Message, state: FSMContext):
    await get_or_create_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name
    )
    await _start_review_flow(message, state, message.from_user.id)


@router.callback_query(F.data == "new_review")
async def cb_new_review(callback: CallbackQuery, state: FSMContext):
    await get_or_create_user(
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name
    )
    await _start_review_flow(callback.message, state, callback.from_user.id)
    await callback.answer()


async def _start_review_flow(message: Message, state: FSMContext, user_id: int):
    """Начало флоу — показываем выбор стека."""
    stacks = await get_all_stacks()
    if not stacks:
        await message.answer("❌ Стеки ещё не настроены. Попроси администратора добавить стеки.")
        return

    buttons = [
        [InlineKeyboardButton(text=s["name"], callback_data=f"rev_stack:{s['id']}")]
        for s in stacks
    ]
    # Сохраняем user_id явно чтобы не зависеть от message.chat.id
    await state.update_data(author_id=user_id)
    await state.set_state(ReviewStates.choose_stack)
    await message.answer("Выбери стек технологий:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


# ─── Шаг 1: стек ──────────────────────────────────────────────────────────────

@router.callback_query(ReviewStates.choose_stack, F.data.startswith("rev_stack:"))
async def choose_stack(callback: CallbackQuery, state: FSMContext):
    stack_id = int(callback.data.split(":")[1])
    stack = await get_stack(stack_id)
    if not stack:
        await callback.answer("Стек не найден", show_alert=True)
        return
    await state.update_data(stack_id=stack_id, stack_name=stack["name"])
    await state.set_state(ReviewStates.enter_pr_url)
    await callback.message.answer(
        f"Стек: <b>{stack['name']}</b>\n\nВставь ссылку на PR/MR:", parse_mode="HTML"
    )
    await callback.answer()


# ─── Шаг 2: ссылка на PR ──────────────────────────────────────────────────────

@router.message(ReviewStates.enter_pr_url)
async def enter_pr_url(message: Message, state: FSMContext):
    url = message.text.strip()
    if not url.startswith("http"):
        await message.answer("Похоже это не ссылка. Вставь URL на PR/MR (начинается с http):")
        return
    await state.update_data(pr_url=url)
    await state.set_state(ReviewStates.enter_description)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Пропустить", callback_data="rev_skip_desc")]
    ])
    await message.answer("Добавь краткое описание (опционально):", reply_markup=kb)


# ─── Шаг 3: описание ──────────────────────────────────────────────────────────

@router.message(ReviewStates.enter_description)
async def enter_description(message: Message, state: FSMContext):
    await state.update_data(description=message.text.strip())
    await _show_release_date_selection(message, state)


@router.callback_query(ReviewStates.enter_description, F.data == "rev_skip_desc")
async def skip_description(callback: CallbackQuery, state: FSMContext):
    await state.update_data(description="")
    await _show_release_date_selection(callback.message, state)
    await callback.answer()


# ─── Шаг 4: дата релиза ───────────────────────────────────────────────────────

async def _show_release_date_selection(message: Message, state: FSMContext):
    data = await state.get_data()
    stack_id = data.get("stack_id")
    if not stack_id:
        await message.answer("❌ Что-то пошло не так. Начни заново: /review")
        await state.clear()
        return

    upcoming = await get_upcoming_dates_for_stack(stack_id)

    if not upcoming:
        await state.update_data(release_date="")
        await _show_reviewer_selection(message, state)
        return

    await state.set_state(ReviewStates.choose_release_date)

    buttons = []
    for d in upcoming:
        days = days_until(d)
        label = format_release_date(d)
        warn = " ⚠️" if days <= 2 else ""
        buttons.append([InlineKeyboardButton(
            text=f"{label}{warn}",
            callback_data=f"rev_release:{d.isoformat()}"
        )])
    buttons.append([InlineKeyboardButton(text="Пропустить", callback_data="rev_skip_release")])

    await message.answer(
        "📅 <b>Выбери дату релиза фичи</b>\n"
        "<i>Показаны все слоты на ближайший месяц</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )


@router.callback_query(ReviewStates.choose_release_date, F.data.startswith("rev_release:"))
async def choose_release_date(callback: CallbackQuery, state: FSMContext):
    # "rev_release:2026-03-03" -> split(":", 1) -> ["rev_release", "2026-03-03"]
    release_date = callback.data.split(":", 1)[1]
    await state.update_data(release_date=release_date)
    await _show_reviewer_selection(callback.message, state)
    await callback.answer()


@router.callback_query(ReviewStates.choose_release_date, F.data == "rev_skip_release")
async def skip_release_date(callback: CallbackQuery, state: FSMContext):
    await state.update_data(release_date="")
    await _show_reviewer_selection(callback.message, state)
    await callback.answer()


# ─── Шаг 5: ревьюеры ──────────────────────────────────────────────────────────

async def _show_reviewer_selection(message: Message, state: FSMContext):
    data = await state.get_data()
    stack_id = data.get("stack_id")
    if not stack_id:
        await message.answer("❌ Что-то пошло не так. Начни заново: /review")
        await state.clear()
        return

    reviewers = await get_reviewers_for_stack(stack_id)
    if not reviewers:
        await message.answer("❌ В этом стеке нет доступных ревьюеров. Попроси администратора добавить их.")
        await state.clear()
        return

    await state.update_data(
        selected_reviewers=[],
        all_reviewers={str(r["tg_id"]): r for r in reviewers}
    )
    await state.set_state(ReviewStates.choose_reviewers)
    await message.answer(
        "Выбери ревьюеров:\n<i>(🏆 — рекомендуется, меньше открытых ревью)</i>",
        reply_markup=_build_reviewer_kb(reviewers, []),
        parse_mode="HTML"
    )


def _build_reviewer_kb(reviewers: list, selected_ids: list) -> InlineKeyboardMarkup:
    buttons = []
    for r in reviewers:
        name = f"@{r['username']}" if r["username"] else r["full_name"]
        load = r.get("open_reviews", 0)
        load_icon = "🏆" if load == 0 else f"({load} ревью)"
        selected = "✅ " if r["tg_id"] in selected_ids else ""
        buttons.append([InlineKeyboardButton(
            text=f"{selected}{name} {load_icon}",
            callback_data=f"rev_pick:{r['tg_id']}"
        )])
    if selected_ids:
        buttons.append([InlineKeyboardButton(text="➡️ Продолжить", callback_data="rev_confirm")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


@router.callback_query(ReviewStates.choose_reviewers, F.data.startswith("rev_pick:"))
async def pick_reviewer(callback: CallbackQuery, state: FSMContext):
    reviewer_id = int(callback.data.split(":")[1])
    data = await state.get_data()
    selected = list(data.get("selected_reviewers", []))
    if reviewer_id in selected:
        selected.remove(reviewer_id)
    else:
        selected.append(reviewer_id)
    await state.update_data(selected_reviewers=selected)
    all_reviewers = list(data["all_reviewers"].values())
    await callback.message.edit_reply_markup(reply_markup=_build_reviewer_kb(all_reviewers, selected))
    await callback.answer()


@router.callback_query(ReviewStates.choose_reviewers, F.data == "rev_confirm")
async def confirm_review(callback: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    selected_ids = data.get("selected_reviewers", [])

    if not selected_ids:
        await callback.answer("Выбери хотя бы одного ревьюера", show_alert=True)
        return

    # Берём author_id из state (сохранён в начале флоу)
    author_id = data.get("author_id", callback.from_user.id)
    await state.clear()

    request_id = await create_review_request(
        author_id=author_id,
        stack_id=data["stack_id"],
        pr_url=data["pr_url"],
        description=data.get("description", ""),
        release_date=data.get("release_date", "")
    )

    for rid in selected_ids:
        await assign_reviewer(request_id, rid)

    request = await get_review_request(request_id)
    assignments = await get_assignments(request_id)

    if config.GROUP_CHAT_ID:
        try:
            group_msg = await bot.send_message(
                chat_id=config.GROUP_CHAT_ID,
                text=format_review_card(request, assignments),
                parse_mode="HTML"
            )
            await set_group_message_id(request_id, group_msg.message_id)
        except Exception as e:
            logger.error(f"Failed to post to group: {e}")

    for rid in selected_ids:
        try:
            await bot.send_message(
                chat_id=rid,
                text=format_reviewer_notification(request),
                reply_markup=make_reviewer_action_kb(request_id),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not notify reviewer {rid}: {e}")

    reviewer_names = [f"@{a['username']}" if a["username"] else a["full_name"] for a in assignments]

    release_info = ""
    if data.get("release_date"):
        try:
            rd = date.fromisoformat(data["release_date"])
            release_info = f"\n🚀 Дата релиза: {format_release_date(rd)}"
        except Exception:
            pass

    await callback.message.answer(
        f"✅ Запрос на ревью <b>#{request_id}</b> создан!\n\n"
        f"Ревьюеры уведомлены: {', '.join(reviewer_names)}"
        f"{release_info}",
        parse_mode="HTML"
    )
    await callback.answer()


# ─── Мои открытые ревью ───────────────────────────────────────────────────────

@router.message(Command("myreviews"))
async def cmd_my_reviews(message: Message):
    await _show_my_reviews(message, message.from_user.id)


@router.callback_query(F.data == "my_reviews")
async def cb_my_reviews(callback: CallbackQuery):
    await _show_my_reviews(callback.message, callback.from_user.id)
    await callback.answer()


async def _show_my_reviews(message: Message, user_id: int):
    reviews = await get_open_reviews_for_author(user_id)

    if not reviews:
        await message.answer("У тебя нет открытых ревью 🎉")
        return

    text = "📋 <b>Твои открытые ревью:</b>\n\n"
    buttons = []
    for r in reviews:
        text += f"#{r['id']} — {r['stack_name']} — {r['pr_url'][:50]}...\n"
        text += f"  Апрувов: {r['approvals_count']}\n"
        if r.get("release_date"):
            try:
                rd = date.fromisoformat(r["release_date"])
                days = days_until(rd)
                warn = " ⚠️" if days <= 2 else ""
                text += f"  🚀 Релиз: {rd.strftime('%d.%m.%Y')}{warn}\n"
            except Exception:
                pass
        text += "\n"
        buttons.append([InlineKeyboardButton(
            text=f"🔒 Закрыть #{r['id']}",
            callback_data=f"close_review:{r['id']}"
        )])

    await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML")


@router.callback_query(F.data.startswith("close_review:"))
async def handle_close_review(callback: CallbackQuery, bot: Bot):
    request_id = int(callback.data.split(":")[1])
    request = await get_review_request(request_id)

    if not request or request["author_id"] != callback.from_user.id:
        await callback.answer("Это не твоё ревью", show_alert=True)
        return

    await close_review(request_id)

    if config.GROUP_CHAT_ID and request.get("group_message_id"):
        assignments = await get_assignments(request_id)
        request = dict(request)
        request["status"] = "closed"
        try:
            await bot.edit_message_text(
                chat_id=config.GROUP_CHAT_ID,
                message_id=request["group_message_id"],
                text=format_review_card(request, assignments),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not update group message: {e}")

    await callback.answer(f"Ревью #{request_id} закрыто", show_alert=True)


# ─── Список ревью к дате ──────────────────────────────────────────────────────

def _make_progress_bar(current: int, total: int, length: int = 8) -> str:
    filled = round(current / total * length) if total > 0 else 0
    return "█" * filled + "░" * (length - filled)


async def _show_date_picker_for_reviews(message: Message, state: FSMContext):
    dates = await get_all_release_dates_with_reviews()
    if not dates:
        await message.answer("📭 Нет активных ревью с датой релиза.")
        return

    await state.set_state(ReviewByDateStates.choose_date)
    buttons = []
    for d in dates:
        try:
            rd = date.fromisoformat(d["release_date"])
            days = (rd - date.today()).days
            label = rd.strftime("%d.%m.%Y")
            total = d["total"]
            approved = d["approved_count"]
            warn = " 🔥" if 0 < days <= 2 else (" ⚠️" if days <= 0 else "")
            btn_text = f"📅 {label}{warn} — ✅{approved}/{total}"
        except Exception:
            btn_text = d["release_date"]
        buttons.append([InlineKeyboardButton(
            text=btn_text,
            callback_data=f"rbd:{d['release_date']}"
        )])

    await message.answer(
        "📅 <b>Выбери дату релиза</b>\n<i>Показаны только даты с активными ревью</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )


@router.callback_query(ReviewByDateStates.choose_date, F.data.startswith("rbd:"))
async def cb_reviews_by_date(callback: CallbackQuery, state: FSMContext):
    release_date = callback.data.split(":", 1)[1]
    await state.clear()
    await _show_reviews_for_date(callback.message, release_date)
    await callback.answer()


async def _show_reviews_for_date(message: Message, release_date: str):
    reviews = await get_reviews_by_release_date(release_date)

    try:
        rd = date.fromisoformat(release_date)
        days = (rd - date.today()).days
        date_label = rd.strftime("%d.%m.%Y (%A)")
        if days > 0:
            date_header = f"через {days} дн."
        elif days == 0:
            date_header = "сегодня! 🔥"
        else:
            date_header = f"прошло {abs(days)} дн. назад"
    except Exception:
        date_label = release_date
        date_header = ""

    if not reviews:
        await message.answer(f"📭 Нет активных ревью к дате {date_label}.")
        return

    total = len(reviews)
    fully_approved = sum(1 for r in reviews if r["status"] == "approved")

    text = (
        f"📅 <b>Ревью к релизу {date_label}</b>\n"
        f"<i>{date_header}</i>\n\n"
        f"📊 Итого: <b>{fully_approved}/{total}</b> получили все апрувы "
        f"[{_make_progress_bar(fully_approved, total)}]\n\n"
    )

    for r in reviews:
        author = f"@{r['author_username']}" if r["author_username"] else r["author_name"]
        pr_short = r["pr_url"]
        if len(pr_short) > 55:
            pr_short = pr_short[:52] + "..."
        approvals = r["approvals_count"]
        min_approvals = r["min_approvals"]
        bar = _make_progress_bar(approvals, min_approvals)
        status_icon = "✅" if r["status"] == "approved" else "🔍"

        text += (
            f"{status_icon} <b>#{r['id']}</b> — {r['stack_name']}\n"
            f"👤 {author}\n"
            f"🔗 {pr_short}\n"
            f"{'✅ ' + str(approvals)}/{min_approvals} апрувов [{bar}]\n"
        )
        if r.get("description"):
            text += f"📝 {r['description'][:80]}\n"
        text += "\n"

    await message.answer(text, parse_mode="HTML")


# ─── Статистика к дате ────────────────────────────────────────────────────────

async def _show_date_picker_for_stats(message: Message, state: FSMContext):
    dates = await get_all_release_dates_with_reviews()
    if not dates:
        await message.answer("📭 Нет ревью с датой релиза.")
        return

    await state.set_state(ReviewByDateStates.choose_stats_date)
    buttons = []
    for d in dates:
        try:
            rd = date.fromisoformat(d["release_date"])
            label = rd.strftime("%d.%m.%Y")
            total = d["total"]
            approved = d["approved_count"]
            btn_text = f"📊 {label} — {approved}/{total} готово"
        except Exception:
            btn_text = d["release_date"]
        buttons.append([InlineKeyboardButton(
            text=btn_text,
            callback_data=f"stats:{d['release_date']}"
        )])

    await message.answer(
        "📊 <b>Статистика по дате релиза</b>\nВыбери дату:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )


@router.callback_query(ReviewByDateStates.choose_stats_date, F.data.startswith("stats:"))
async def cb_stats_by_date(callback: CallbackQuery, state: FSMContext):
    release_date = callback.data.split(":", 1)[1]
    await state.clear()
    await _show_stats_for_date(callback.message, release_date)
    await callback.answer()


async def _show_stats_for_date(message: Message, release_date: str):
    from models.database import fetchall

    reviews = await get_reviews_by_release_date(release_date)

    try:
        rd = date.fromisoformat(release_date)
        days = (rd - date.today()).days
        date_label = rd.strftime("%d.%m.%Y")
        if days > 0:
            urgency = f"⏳ До релиза: <b>{days} дн.</b>"
        elif days == 0:
            urgency = "🔥 <b>Релиз сегодня!</b>"
        else:
            urgency = f"📌 Релиз прошёл <b>{abs(days)} дн. назад</b>"
    except Exception:
        date_label = release_date
        urgency = ""

    if not reviews:
        await message.answer(f"📭 Нет ревью к дате {date_label}.")
        return

    total = len(reviews)
    fully_approved = sum(1 for r in reviews if r["status"] == "approved")
    in_progress = total - fully_approved
    total_approvals = sum(r["approvals_count"] for r in reviews)
    total_needed = sum(r["min_approvals"] for r in reviews)
    overall_bar = _make_progress_bar(total_approvals, total_needed)

    text = (
        f"📊 <b>Статистика к релизу {date_label}</b>\n"
        f"{urgency}\n\n"
        f"📦 Всего PR: <b>{total}</b>\n"
        f"✅ Готовы к мержу: <b>{fully_approved}</b>\n"
        f"🔍 В процессе: <b>{in_progress}</b>\n\n"
        f"Общий прогресс: {total_approvals}/{total_needed} апрувов\n"
        f"[{overall_bar}] {round(total_approvals/total_needed*100) if total_needed else 0}%\n\n"
        f"<b>Детали по PR:</b>\n"
    )

    for r in reviews:
        author = f"@{r['author_username']}" if r["author_username"] else r["author_name"]
        approvals = r["approvals_count"]
        min_approvals = r["min_approvals"]
        bar = _make_progress_bar(approvals, min_approvals)
        icon = "✅" if r["status"] == "approved" else ("🔥" if days <= 2 else "🔍")
        text += (
            f"{icon} <b>#{r['id']}</b> {r['stack_name']} — {author}\n"
            f"   [{bar}] {approvals}/{min_approvals}\n"
        )

    await message.answer(text, parse_mode="HTML")
