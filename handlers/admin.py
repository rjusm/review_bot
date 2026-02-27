import logging
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from config import Config
from services.user_service import (
    get_or_create_user, is_admin, get_all_users,
    assign_stack_to_user, remove_stack_from_user, set_admin
)
from services.stack_service import (
    create_stack, get_all_stacks, get_stack, update_stack, delete_stack
)
from services.release_service import get_slots_for_stack, add_slot, remove_slot, WEEKDAY_NAMES

logger = logging.getLogger(__name__)
router = Router()
config = Config()


class AdminStates(StatesGroup):
    stack_name = State()
    stack_min_approvals = State()
    stack_reminder_interval = State()
    stack_reminder_max = State()
    stack_quiet_start = State()
    stack_quiet_end = State()
    edit_stack_value = State()
    set_admin_id = State()


async def _check_admin(user_id: int) -> bool:
    return await is_admin(user_id) or user_id in config.ADMIN_IDS


# ─── /admin ───────────────────────────────────────────────────────────────────

@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    await get_or_create_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name
    )
    if not await _check_admin(message.from_user.id):
        await message.answer("⛔ У тебя нет прав администратора.")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📚 Стеки", callback_data="admin:stacks"),
         InlineKeyboardButton(text="👥 Пользователи", callback_data="admin:users")],
        [InlineKeyboardButton(text="➕ Создать стек", callback_data="admin:create_stack")],
    ])
    await message.answer("🛠 <b>Панель администратора</b>", reply_markup=kb, parse_mode="HTML")


# ─── Список стеков ─────────────────────────────────────────────────────────────

@router.callback_query(F.data == "admin:stacks")
async def show_stacks(callback: CallbackQuery, state: FSMContext):
    stacks = await get_all_stacks()
    if not stacks:
        await callback.message.edit_text(
            "Стеков пока нет. Создай первый!",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="➕ Создать стек", callback_data="admin:create_stack")]
            ])
        )
        await callback.answer()
        return

    text = "📚 <b>Стеки:</b>\n\n"
    buttons = []
    for s in stacks:
        text += (
            f"<b>{s['name']}</b>\n"
            f"  Мин. апрувов: {s['min_approvals']}\n"
            f"  Напоминание каждые: {s['reminder_interval_h']}ч (макс {s['reminder_max']})\n"
            f"  Тихое время: {s['quiet_start']}:00 — {s['quiet_end']}:00\n\n"
        )
        buttons.append([
            InlineKeyboardButton(text=f"✏️ {s['name']}", callback_data=f"admin:edit_stack:{s['id']}"),
            InlineKeyboardButton(text="🗑", callback_data=f"admin:del_stack:{s['id']}"),
        ])

    buttons.append([InlineKeyboardButton(text="➕ Создать стек", callback_data="admin:create_stack")])
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML")
    await callback.answer()


# ─── Создание стека ────────────────────────────────────────────────────────────

@router.callback_query(F.data == "admin:create_stack")
async def start_create_stack(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.stack_name)
    await callback.message.answer("Введи название стека (например: Python, Frontend, iOS):")
    await callback.answer()


@router.message(AdminStates.stack_name)
async def get_stack_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip())
    await state.set_state(AdminStates.stack_min_approvals)
    await message.answer("Минимальное количество апрувов для мержа? (например: 2)")


@router.message(AdminStates.stack_min_approvals)
async def get_stack_min_approvals(message: Message, state: FSMContext):
    try:
        val = int(message.text.strip())
    except ValueError:
        await message.answer("Введи целое число")
        return
    await state.update_data(min_approvals=val)
    await state.set_state(AdminStates.stack_reminder_interval)
    await message.answer("Интервал напоминаний (в часах, например: 4):")


@router.message(AdminStates.stack_reminder_interval)
async def get_stack_reminder_interval(message: Message, state: FSMContext):
    try:
        val = int(message.text.strip())
    except ValueError:
        await message.answer("Введи целое число")
        return
    await state.update_data(reminder_interval_h=val)
    await state.set_state(AdminStates.stack_reminder_max)
    await message.answer("Максимум напоминаний для одного ревью (например: 3):")


@router.message(AdminStates.stack_reminder_max)
async def get_stack_reminder_max(message: Message, state: FSMContext):
    try:
        val = int(message.text.strip())
    except ValueError:
        await message.answer("Введи целое число")
        return
    await state.update_data(reminder_max=val)
    await state.set_state(AdminStates.stack_quiet_start)
    await message.answer("Тихие часы — начало (час 0-23, например: 22):")


@router.message(AdminStates.stack_quiet_start)
async def get_stack_quiet_start(message: Message, state: FSMContext):
    try:
        val = int(message.text.strip())
        assert 0 <= val <= 23
    except (ValueError, AssertionError):
        await message.answer("Введи час от 0 до 23")
        return
    await state.update_data(quiet_start=val)
    await state.set_state(AdminStates.stack_quiet_end)
    await message.answer("Тихие часы — конец (час 0-23, например: 9):")


@router.message(AdminStates.stack_quiet_end)
async def get_stack_quiet_end(message: Message, state: FSMContext):
    try:
        val = int(message.text.strip())
        assert 0 <= val <= 23
    except (ValueError, AssertionError):
        await message.answer("Введи час от 0 до 23")
        return
    data = await state.get_data()
    await state.clear()

    stack_id = await create_stack(
        name=data["name"],
        min_approvals=data["min_approvals"],
        reminder_interval_h=data["reminder_interval_h"],
        reminder_max=data["reminder_max"],
        quiet_start=data["quiet_start"],
        quiet_end=val,
    )
    await message.answer(
        f"✅ Стек <b>{data['name']}</b> создан!\n"
        f"Назначь ревьюеров: /admin → Пользователи\n"
        f"Добавь слоты релизов: /admin → Стеки → ✏️ {data['name']} → 📅 Слоты релизов",
        parse_mode="HTML"
    )


# ─── Удаление стека ────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("admin:del_stack:"))
async def delete_stack_handler(callback: CallbackQuery, state: FSMContext):
    stack_id = int(callback.data.split(":")[2])
    stack = await get_stack(stack_id)
    if stack:
        await delete_stack(stack_id)
        await callback.answer(f"Стек {stack['name']} удалён", show_alert=True)
    await show_stacks(callback, state)


# ─── Редактирование стека ──────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("admin:edit_stack:"))
async def edit_stack_menu(callback: CallbackQuery, state: FSMContext):
    stack_id = int(callback.data.split(":")[2])
    stack = await get_stack(stack_id)
    if not stack:
        await callback.answer("Стек не найден", show_alert=True)
        return

    await state.update_data(editing_stack_id=stack_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Мин. апрувов", callback_data=f"sedit:min_approvals:{stack_id}"),
         InlineKeyboardButton(text="Интервал напомин.", callback_data=f"sedit:reminder_interval_h:{stack_id}")],
        [InlineKeyboardButton(text="Макс. напомин.", callback_data=f"sedit:reminder_max:{stack_id}"),
         InlineKeyboardButton(text="Тихие часы начало", callback_data=f"sedit:quiet_start:{stack_id}")],
        [InlineKeyboardButton(text="Тихие часы конец", callback_data=f"sedit:quiet_end:{stack_id}")],
        [InlineKeyboardButton(text="📅 Слоты релизов", callback_data=f"admin:release_slots:{stack_id}")],
    ])
    await callback.message.answer(
        f"✏️ Редактируешь стек <b>{stack['name']}</b>. Что меняем?",
        reply_markup=kb, parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sedit:"))
async def edit_stack_field(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split(":")
    field, stack_id = parts[1], int(parts[2])
    await state.update_data(editing_stack_id=stack_id, editing_field=field)
    await state.set_state(AdminStates.edit_stack_value)
    labels = {
        "min_approvals": "минимальное количество апрувов",
        "reminder_interval_h": "интервал напоминаний (часы)",
        "reminder_max": "максимум напоминаний",
        "quiet_start": "начало тихих часов (0-23)",
        "quiet_end": "конец тихих часов (0-23)",
    }
    await callback.message.answer(
        f"Введи новое значение для: <b>{labels.get(field, field)}</b>", parse_mode="HTML"
    )
    await callback.answer()


@router.message(AdminStates.edit_stack_value)
async def save_stack_field(message: Message, state: FSMContext):
    data = await state.get_data()
    try:
        val = int(message.text.strip())
    except ValueError:
        await message.answer("Введи целое число")
        return
    await update_stack(data["editing_stack_id"], **{data["editing_field"]: val})
    await state.clear()
    await message.answer("✅ Сохранено!")


# ─── Управление пользователями ─────────────────────────────────────────────────

@router.callback_query(F.data == "admin:users")
async def show_users(callback: CallbackQuery, state: FSMContext):
    users = await get_all_users()
    stacks = await get_all_stacks()

    if not users:
        await callback.message.edit_text("Пользователей пока нет. Они появятся когда напишут боту.")
        await callback.answer()
        return

    stack_buttons = [
        [InlineKeyboardButton(text=f"👥 {s['name']}", callback_data=f"admin:stack_users:{s['id']}")]
        for s in stacks
    ]
    stack_buttons.append([InlineKeyboardButton(text="🔑 Назначить админа", callback_data="admin:set_admin")])

    text = f"👥 Всего пользователей: {len(users)}\n\nВыбери стек чтобы управлять ревьюерами:"
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=stack_buttons))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:stack_users:"))
async def show_stack_users(callback: CallbackQuery, state: FSMContext):
    stack_id = int(callback.data.split(":")[2])
    stack = await get_stack(stack_id)
    if not stack:
        await callback.answer("Стек не найден", show_alert=True)
        return

    all_users = await get_all_users()
    from services.user_service import get_reviewers_for_stack
    reviewers = await get_reviewers_for_stack(stack_id)
    reviewer_ids = {r["tg_id"] for r in reviewers}

    buttons = []
    for u in all_users:
        name = f"@{u['username']}" if u["username"] else u["full_name"]
        in_stack = u["tg_id"] in reviewer_ids
        icon = "✅" if in_stack else "➕"
        action = "remove" if in_stack else "add"
        buttons.append([InlineKeyboardButton(
            text=f"{icon} {name}",
            callback_data=f"admin:toggle_reviewer:{stack_id}:{u['tg_id']}:{action}"
        )])

    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="admin:users")])
    await callback.message.edit_text(
        f"👥 Ревьюеры стека <b>{stack['name']}</b>:\n(✅ — в стеке, ➕ — добавить)",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:toggle_reviewer:"))
async def toggle_reviewer(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split(":")
    stack_id, user_id, action = int(parts[2]), int(parts[3]), parts[4]

    if action == "add":
        await assign_stack_to_user(user_id, stack_id)
        await callback.answer("Добавлен в стек ✅")
    else:
        await remove_stack_from_user(user_id, stack_id)
        await callback.answer("Убран из стека")

    # Обновляем список — переиспользуем хэндлер через правильный callback_data
    from aiogram.types import BufferedInputFile
    # Просто перерисовываем напрямую
    stack = await get_stack(stack_id)
    all_users = await get_all_users()
    from services.user_service import get_reviewers_for_stack
    reviewers = await get_reviewers_for_stack(stack_id)
    reviewer_ids = {r["tg_id"] for r in reviewers}

    buttons = []
    for u in all_users:
        name = f"@{u['username']}" if u["username"] else u["full_name"]
        in_stack = u["tg_id"] in reviewer_ids
        icon = "✅" if in_stack else "➕"
        action_new = "remove" if in_stack else "add"
        buttons.append([InlineKeyboardButton(
            text=f"{icon} {name}",
            callback_data=f"admin:toggle_reviewer:{stack_id}:{u['tg_id']}:{action_new}"
        )])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="admin:users")])

    await callback.message.edit_text(
        f"👥 Ревьюеры стека <b>{stack['name']}</b>:\n(✅ — в стеке, ➕ — добавить)",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "admin:set_admin")
async def start_set_admin(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.set_admin_id)
    await callback.message.answer("Введи Telegram ID пользователя которого хочешь сделать админом:")
    await callback.answer()


@router.message(AdminStates.set_admin_id)
async def do_set_admin(message: Message, state: FSMContext):
    try:
        tg_id = int(message.text.strip())
    except ValueError:
        await message.answer("Введи числовой Telegram ID")
        return
    await set_admin(tg_id, True)
    await state.clear()
    await message.answer(f"✅ Пользователь {tg_id} теперь администратор бота.")


# ─── Слоты релизов ────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("admin:release_slots:"))
async def show_release_slots(callback: CallbackQuery, state: FSMContext):
    stack_id = int(callback.data.split(":")[2])
    await _render_slots(callback, stack_id)
    await callback.answer()


@router.callback_query(F.data.startswith("admin:slot_add:"))
async def slot_add(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split(":")
    stack_id, weekday = int(parts[2]), int(parts[3])
    await add_slot(stack_id, weekday)
    await callback.answer(f"✅ {WEEKDAY_NAMES[weekday]} добавлен")
    await _render_slots(callback, stack_id)


@router.callback_query(F.data.startswith("admin:slot_remove:"))
async def slot_remove(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split(":")
    stack_id, slot_id = int(parts[2]), int(parts[3])
    await remove_slot(slot_id)
    await callback.answer("Убрано")
    await _render_slots(callback, stack_id)


async def _render_slots(callback: CallbackQuery, stack_id: int):
    stack = await get_stack(stack_id)
    if not stack:
        await callback.answer("Стек не найден", show_alert=True)
        return

    slots = await get_slots_for_stack(stack_id)
    existing_weekdays = {s["weekday"]: s["id"] for s in slots}

    text = (
        f"📅 <b>Слоты релизов — {stack['name']}</b>\n\n"
        f"Отмеченные дни недели будут предлагаться как даты релизов "
        f"при создании ревью в этом стеке.\n\n"
        f"✅ — включён, нажми чтобы убрать\n"
        f"➕ — выключен, нажми чтобы добавить"
    )

    buttons = []
    row = []
    for i, name in enumerate(WEEKDAY_NAMES):
        if i in existing_weekdays:
            icon = "✅"
            action = f"admin:slot_remove:{stack_id}:{existing_weekdays[i]}"
        else:
            icon = "➕"
            action = f"admin:slot_add:{stack_id}:{i}"
        row.append(InlineKeyboardButton(text=f"{icon} {name[:2]}", callback_data=action))
        if len(row) == 4 or i == 6:
            buttons.append(row)
            row = []

    buttons.append([InlineKeyboardButton(text="◀️ Назад к стекам", callback_data="admin:stacks")])

    await callback.message.edit_text(
        text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML"
    )
