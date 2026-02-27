import logging
from aiogram import Router, F, Bot
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton
)

from config import Config
from services.user_service import get_or_create_user
from services.review_service import (
    get_review_request, get_assignments, get_assignment,
    update_assignment_status, is_fully_approved,
    reset_changes_to_pending, get_changes_assignments
)
from services.formatters import (
    format_review_card,
    format_author_approved_notification,
    format_reviewer_recheck_notification,
)

logger = logging.getLogger(__name__)
router = Router()
config = Config()


class ReviewerStates(StatesGroup):
    entering_comment = State()


def _reviewer_kb(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Approve", callback_data=f"approve:{request_id}"),
        InlineKeyboardButton(text="🔄 Request Changes", callback_data=f"changes:{request_id}"),
        InlineKeyboardButton(text="❌ Decline", callback_data=f"decline:{request_id}"),
    ]])


def _fixed_kb(request_id: int) -> InlineKeyboardMarkup:
    """Кнопка для автора после получения Request Changes."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Готово, исправил!", callback_data=f"fixed:{request_id}"),
    ]])


# ─── /myjobs ──────────────────────────────────────────────────────────────────

@router.message(Command("myjobs"))
async def cmd_my_jobs(message: Message):
    await get_or_create_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name
    )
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


async def _get_pending_for_reviewer(reviewer_id: int) -> list[dict]:
    from services.review_service import get_pending_assignments_for_reviewer
    return await get_pending_assignments_for_reviewer(reviewer_id)


# ─── Approve ──────────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("approve:"))
async def handle_approve(callback: CallbackQuery, bot: Bot):
    request_id = int(callback.data.split(":")[1])
    request = await get_review_request(request_id)
    if not request:
        await callback.answer("Ревью не найдено", show_alert=True)
        return

    assignment = await get_assignment(request_id, callback.from_user.id)
    if not assignment:
        await callback.answer("Ты не назначен на это ревью", show_alert=True)
        return

    if assignment["status"] == "approved":
        await callback.answer("Ты уже апрувнул это ревью ✅", show_alert=True)
        return

    await update_assignment_status(request_id, callback.from_user.id, "approved")

    assignments = await get_assignments(request_id)
    request = await get_review_request(request_id)
    await _update_group_card(bot, request, assignments)

    if await is_fully_approved(request_id):
        try:
            await bot.send_message(
                chat_id=request["author_id"],
                text=format_author_approved_notification(request),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not notify author: {e}")

    await callback.answer("✅ Апрув засчитан!")
    try:
        await callback.message.edit_text(
            callback.message.text + f"\n\n✅ <b>Ты апрувнул ревью #{request_id}</b>",
            parse_mode="HTML"
        )
    except Exception:
        pass


# ─── Request Changes ──────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("changes:"))
async def handle_changes(callback: CallbackQuery, state: FSMContext):
    request_id = int(callback.data.split(":")[1])

    assignment = await get_assignment(request_id, callback.from_user.id)
    if not assignment:
        await callback.answer("Ты не назначен на это ревью", show_alert=True)
        return

    await state.set_state(ReviewerStates.entering_comment)
    await state.update_data(request_id=request_id)
    await callback.message.answer("💬 Напиши комментарий с пожеланиями по изменениям:")
    await callback.answer()


@router.message(ReviewerStates.entering_comment)
async def process_changes_comment(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    request_id = data["request_id"]
    comment = message.text.strip()
    await state.clear()

    request = await get_review_request(request_id)
    if not request:
        await message.answer("Ревью не найдено")
        return

    await update_assignment_status(request_id, message.from_user.id, "changes", comment)

    assignments = await get_assignments(request_id)
    request = await get_review_request(request_id)
    await _update_group_card(bot, request, assignments)

    # Уведомляем автора с кнопкой "Готово, исправил"
    reviewer_name = f"@{message.from_user.username}" if message.from_user.username else message.from_user.full_name
    try:
        await bot.send_message(
            chat_id=request["author_id"],
            text=(
                f"🔄 <b>Ревьюер просит изменений</b>\n\n"
                f"👤 {reviewer_name}\n"
                f"🔗 {request['pr_url']}\n\n"
                f"💬 <i>{comment}</i>\n\n"
                f"Когда внесёшь правки — нажми кнопку ниже, бот уведомит ревьюера."
            ),
            reply_markup=_fixed_kb(request_id),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.warning(f"Could not notify author: {e}")

    await message.answer(f"🔄 Запрос изменений для ревью #{request_id} отправлен автору.")


# ─── Автор нажал "Готово, исправил" ──────────────────────────────────────────

@router.callback_query(F.data.startswith("fixed:"))
async def handle_fixed(callback: CallbackQuery, bot: Bot):
    request_id = int(callback.data.split(":")[1])
    request = await get_review_request(request_id)

    if not request:
        await callback.answer("Ревью не найдено", show_alert=True)
        return

    # Проверяем что это действительно автор
    if request["author_id"] != callback.from_user.id:
        await callback.answer("Это не твоё ревью", show_alert=True)
        return

    if request["status"] != "open":
        await callback.answer("Это ревью уже закрыто", show_alert=True)
        return

    # Получаем всех ревьюеров которые поставили changes
    changers = await get_changes_assignments(request_id)
    if not changers:
        await callback.answer("Нет ревьюеров ожидающих правок", show_alert=True)
        return

    author_name = f"@{callback.from_user.username}" if callback.from_user.username else callback.from_user.full_name

    # Сбрасываем статус каждого обратно в pending и уведомляем
    for a in changers:
        await reset_changes_to_pending(request_id, a["reviewer_id"])
        try:
            await bot.send_message(
                chat_id=a["reviewer_id"],
                text=format_reviewer_recheck_notification(request, author_name),
                reply_markup=_reviewer_kb(request_id),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not notify reviewer {a['reviewer_id']}: {e}")

    # Обновляем карточку в группе
    assignments = await get_assignments(request_id)
    await _update_group_card(bot, request, assignments)

    await callback.answer("✅ Ревьюеры уведомлены!")
    try:
        await callback.message.edit_text(
            callback.message.text.split("\n\nКогда внесёшь")[0] +
            f"\n\n✅ <b>Ревьюеры уведомлены об исправлениях</b>",
            parse_mode="HTML"
        )
    except Exception:
        pass


# ─── Decline ──────────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("decline:"))
async def handle_decline(callback: CallbackQuery, bot: Bot):
    request_id = int(callback.data.split(":")[1])

    assignment = await get_assignment(request_id, callback.from_user.id)
    if not assignment:
        await callback.answer("Ты не назначен на это ревью", show_alert=True)
        return

    await update_assignment_status(request_id, callback.from_user.id, "declined")

    request = await get_review_request(request_id)
    assignments = await get_assignments(request_id)
    await _update_group_card(bot, request, assignments)

    reviewer_name = f"@{callback.from_user.username}" if callback.from_user.username else callback.from_user.full_name
    try:
        await bot.send_message(
            chat_id=request["author_id"],
            text=(
                f"❌ <b>Ревьюер отказался от ревью</b>\n\n"
                f"👤 {reviewer_name}\n"
                f"🔗 {request['pr_url']}\n\n"
                f"<i>Возможно стоит попросить другого ревьюера.</i>"
            ),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.warning(f"Could not notify author: {e}")

    await callback.answer("Ревью отклонено")
    try:
        await callback.message.edit_text(
            callback.message.text + f"\n\n❌ <b>Ты отказался от ревью #{request_id}</b>",
            parse_mode="HTML"
        )
    except Exception:
        pass


# ─── Утилита: обновить карточку в группе ─────────────────────────────────────

async def _update_group_card(bot: Bot, request: dict, assignments: list):
    if not config.GROUP_CHAT_ID or not request.get("group_message_id"):
        return
    try:
        await bot.edit_message_text(
            chat_id=config.GROUP_CHAT_ID,
            message_id=request["group_message_id"],
            text=format_review_card(request, assignments),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.warning(f"Could not update group message: {e}")
