from datetime import date, timedelta
from models.database import fetchall, execute, fetchone

WEEKDAY_NAMES = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
WEEKDAY_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


async def get_slots_for_stack(stack_id: int) -> list[dict]:
    return await fetchall(
        "SELECT * FROM release_slots WHERE stack_id = ? ORDER BY weekday",
        (stack_id,)
    )


async def add_slot(stack_id: int, weekday: int) -> int:
    label = WEEKDAY_NAMES[weekday]
    existing = await fetchone(
        "SELECT id FROM release_slots WHERE stack_id = ? AND weekday = ?",
        (stack_id, weekday)
    )
    if existing:
        return existing["id"]
    return await execute(
        "INSERT INTO release_slots (stack_id, weekday, label) VALUES (?, ?, ?)",
        (stack_id, weekday, label)
    )


async def remove_slot(slot_id: int):
    await execute("DELETE FROM release_slots WHERE id = ?", (slot_id,))


async def get_upcoming_dates_for_stack(stack_id: int) -> list[date]:
    """Все даты релизов стека на ближайший месяц."""
    slots = await get_slots_for_stack(stack_id)
    if not slots:
        return []

    weekdays = {s["weekday"] for s in slots}
    result = []
    today = date.today()
    until = today + timedelta(days=30)
    check = today + timedelta(days=1)  # начинаем с завтра

    while check <= until:
        if check.weekday() in weekdays:
            result.append(check)
        check += timedelta(days=1)

    return result


def days_until(release_date: date) -> int:
    return (release_date - date.today()).days


def format_release_date(release_date: date) -> str:
    days = days_until(release_date)
    weekday = WEEKDAY_SHORT[release_date.weekday()]
    formatted = release_date.strftime("%d.%m")

    if days <= 0:
        suffix = "сегодня!"
    elif days == 1:
        suffix = "завтра"
    elif days <= 3:
        suffix = f"через {days} дня 🔥"
    elif days <= 7:
        suffix = f"через {days} дней"
    else:
        suffix = f"через {days} дней"

    return f"{weekday} {formatted} ({suffix})"
