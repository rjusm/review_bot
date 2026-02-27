from datetime import date

STATUS_EMOJI = {
    "pending":  "⏳",
    "approved": "✅",
    "changes":  "🔄",
    "declined": "❌",
}

REQUEST_STATUS_EMOJI = {
    "open":     "🔍",
    "approved": "✅",
    "closed":   "🔒",
}

WEEKDAY_NAMES = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def _format_release_inline(release_date_str: str) -> str | None:
    if not release_date_str:
        return None
    try:
        rd = date.fromisoformat(release_date_str)
        days = (rd - date.today()).days
        wd = WEEKDAY_NAMES[rd.weekday()]
        formatted = rd.strftime("%d.%m.%Y")
        if days <= 0:
            return f"🚀 Релиз: {wd} {formatted} (сегодня/прошло!)"
        elif days == 1:
            return f"🚀 Релиз: {wd} {formatted} ⚠️ завтра!"
        elif days <= 2:
            return f"🚀 Релиз: {wd} {formatted} 🔥 через {days} дня!"
        else:
            return f"🚀 Релиз: {wd} {formatted} (через {days} дн.)"
    except Exception:
        return None


def format_review_card(request: dict, assignments: list[dict]) -> str:
    status_icon = REQUEST_STATUS_EMOJI.get(request["status"], "❓")
    author = f"@{request['author_username']}" if request["author_username"] else request["author_name"]

    lines = [
        f"{status_icon} <b>Code Review #{request['id']}</b>",
        f"👤 Автор: {author}",
        f"🏷 Стек: <b>{request['stack_name']}</b>",
        f"🔗 PR: {request['pr_url']}",
    ]

    if request.get("description"):
        lines.append(f"📝 {request['description']}")

    release_line = _format_release_inline(request.get("release_date", ""))
    if release_line:
        lines.append(release_line)

    lines.append("")
    lines.append("👥 Ревьюеры:")

    for a in assignments:
        icon = STATUS_EMOJI.get(a["status"], "❓")
        name = f"@{a['username']}" if a["username"] else a["full_name"]
        line = f"  {icon} {name}"
        if a["status"] == "changes" and a.get("comment"):
            line += f"\n    💬 <i>{a['comment']}</i>"
        lines.append(line)

    lines.append("")
    lines.append(f"✅ Апрувов: <b>{request['approvals_count']}/{request['min_approvals']}</b>")

    if request["status"] == "approved":
        lines.append("\n🎉 <b>Ревью завершено! Можно мержить.</b>")
    elif request["status"] == "closed":
        lines.append("\n🔒 <b>Закрыто автором.</b>")

    return "\n".join(lines)


def format_reviewer_notification(request: dict, is_reminder: bool = False) -> str:
    author = f"@{request['author_username']}" if request.get("author_username") else request.get("author_name", "")
    prefix = "🔔 <b>Напоминание!</b>\n" if is_reminder else ""

    release_line = ""
    rd_str = request.get("release_date", "")
    if rd_str:
        try:
            rd = date.fromisoformat(rd_str)
            days = (rd - date.today()).days
            wd = WEEKDAY_NAMES[rd.weekday()]
            formatted = rd.strftime("%d.%m.%Y")
            if days <= 2:
                release_line = f"🚨 Релиз <b>через {days} дн.</b> — {wd} {formatted}!\n"
            else:
                release_line = f"🚀 Релиз: {wd} {formatted} (через {days} дн.)\n"
        except Exception:
            pass

    return (
        f"{prefix}"
        f"{'🔔' if not is_reminder else '🔁'} Тебя попросили сделать ревью\n\n"
        f"👤 Автор: {author}\n"
        f"🏷 Стек: <b>{request['stack_name']}</b>\n"
        f"🔗 PR: {request['pr_url']}\n"
        + (f"📝 {request['description']}\n" if request.get("description") else "")
        + release_line
        + f"\n<i>Используй кнопки ниже чтобы ответить</i>"
    )


def format_author_approved_notification(request: dict) -> str:
    return (
        f"🎉 <b>Твой PR одобрен!</b>\n\n"
        f"🏷 Стек: {request['stack_name']}\n"
        f"🔗 {request['pr_url']}\n\n"
        f"Набрал нужное количество апрувов. Можно мержить! 🚀"
    )


def format_author_changes_notification(request: dict, reviewer_name: str, comment: str) -> str:
    return (
        f"🔄 <b>Ревьюер просит изменений</b>\n\n"
        f"👤 {reviewer_name}\n"
        f"🔗 {request['pr_url']}\n\n"
        f"💬 <i>{comment}</i>"
    )


def format_author_changes_with_button(request: dict, reviewer_name: str, comment: str, request_id: int) -> tuple[str, dict]:
    """Возвращает текст и kwargs для кнопки 'Готово, исправил'."""
    text = (
        f"🔄 <b>Ревьюер просит изменений</b>\n\n"
        f"👤 {reviewer_name}\n"
        f"🔗 {request['pr_url']}\n\n"
        f"💬 <i>{comment}</i>\n\n"
        f"Когда внесёшь правки — нажми кнопку ниже, бот уведомит ревьюера."
    )
    return text


def format_reviewer_recheck_notification(request: dict, author_name: str) -> str:
    return (
        f"🔁 <b>Автор исправил код</b>\n\n"
        f"👤 {author_name}\n"
        f"🏷 Стек: <b>{request['stack_name']}</b>\n"
        f"🔗 PR: {request['pr_url']}\n\n"
        f"<i>Используй кнопки ниже чтобы ответить</i>"
    )
