from models.database import fetchone, fetchall, execute


async def create_review_request(author_id: int, stack_id: int,
                                 pr_url: str, description: str = "",
                                 release_date: str = "") -> int:
    return await execute(
        """INSERT INTO review_requests (author_id, stack_id, pr_url, description, release_date)
           VALUES (?, ?, ?, ?, ?)""",
        (author_id, stack_id, pr_url, description or "", release_date or "")
    )


async def get_review_request(request_id: int) -> dict | None:
    return await fetchone("""
        SELECT rr.*, s.name as stack_name, s.min_approvals,
               u.username as author_username, u.full_name as author_name,
               rr.release_date
        FROM review_requests rr
        JOIN stacks s ON s.id = rr.stack_id
        JOIN users u ON u.tg_id = rr.author_id
        WHERE rr.id = ?
    """, (request_id,))


async def assign_reviewer(request_id: int, reviewer_id: int) -> int:
    return await execute(
        """INSERT OR IGNORE INTO review_assignments (request_id, reviewer_id)
           VALUES (?, ?)""",
        (request_id, reviewer_id)
    )


async def get_assignments(request_id: int) -> list[dict]:
    return await fetchall("""
        SELECT ra.*, u.username, u.full_name
        FROM review_assignments ra
        JOIN users u ON u.tg_id = ra.reviewer_id
        WHERE ra.request_id = ?
    """, (request_id,))


async def get_assignment(request_id: int, reviewer_id: int) -> dict | None:
    return await fetchone("""
        SELECT * FROM review_assignments
        WHERE request_id = ? AND reviewer_id = ?
    """, (request_id, reviewer_id))


async def update_assignment_status(request_id: int, reviewer_id: int,
                                    status: str, comment: str = ""):
    await execute("""
        UPDATE review_assignments
        SET status = ?, comment = ?, updated_at = datetime('now')
        WHERE request_id = ? AND reviewer_id = ?
    """, (status, comment, request_id, reviewer_id))

    if status == "approved":
        await recalculate_approvals(request_id)


async def reset_changes_to_pending(request_id: int, reviewer_id: int):
    """Сбрасывает статус 'changes' обратно в 'pending' когда автор сообщил что исправил."""
    await execute("""
        UPDATE review_assignments
        SET status = 'pending', comment = '', updated_at = datetime('now')
        WHERE request_id = ? AND reviewer_id = ? AND status = 'changes'
    """, (request_id, reviewer_id))


async def get_changes_assignments(request_id: int) -> list[dict]:
    """Возвращает ревьюеров которые поставили Request Changes на этот запрос."""
    return await fetchall("""
        SELECT ra.*, u.username, u.full_name
        FROM review_assignments ra
        JOIN users u ON u.tg_id = ra.reviewer_id
        WHERE ra.request_id = ? AND ra.status = 'changes'
    """, (request_id,))


async def recalculate_approvals(request_id: int):
    row = await fetchone("""
        SELECT COUNT(*) as cnt FROM review_assignments
        WHERE request_id = ? AND status = 'approved'
    """, (request_id,))
    count = row["cnt"] if row else 0

    await execute("""
        UPDATE review_requests SET approvals_count = ?, updated_at = datetime('now')
        WHERE id = ?
    """, (count, request_id))

    req = await get_review_request(request_id)
    if req and count >= req["min_approvals"] and req["status"] == "open":
        await execute("""
            UPDATE review_requests SET status = 'approved', updated_at = datetime('now')
            WHERE id = ?
        """, (request_id,))
        return True
    return False


async def is_fully_approved(request_id: int) -> bool:
    req = await get_review_request(request_id)
    return bool(req and req["status"] == "approved")


async def set_group_message_id(request_id: int, message_id: int):
    await execute(
        "UPDATE review_requests SET group_message_id = ? WHERE id = ?",
        (message_id, request_id)
    )


async def close_review(request_id: int):
    await execute(
        "UPDATE review_requests SET status = 'closed', updated_at = datetime('now') WHERE id = ?",
        (request_id,)
    )


async def get_open_reviews_for_author(author_id: int) -> list[dict]:
    return await fetchall("""
        SELECT rr.*, s.name as stack_name
        FROM review_requests rr
        JOIN stacks s ON s.id = rr.stack_id
        WHERE rr.author_id = ? AND rr.status = 'open'
        ORDER BY rr.created_at DESC
    """, (author_id,))


async def get_pending_assignments_for_reviewer(reviewer_id: int) -> list[dict]:
    return await fetchall("""
        SELECT ra.*, rr.pr_url, rr.description, rr.id as request_id,
               s.name as stack_name, u.username as author_username, u.full_name as author_name
        FROM review_assignments ra
        JOIN review_requests rr ON rr.id = ra.request_id
        JOIN stacks s ON s.id = rr.stack_id
        JOIN users u ON u.tg_id = rr.author_id
        WHERE ra.reviewer_id = ? AND ra.status = 'pending' AND rr.status = 'open'
    """, (reviewer_id,))


async def get_pending_assignments_for_reminders() -> list[dict]:
    return await fetchall("""
        SELECT ra.*, rr.pr_url, rr.id as request_id,
               s.reminder_interval_h, s.reminder_max, s.quiet_start, s.quiet_end,
               u.username as author_username, u.full_name as author_name
        FROM review_assignments ra
        JOIN review_requests rr ON rr.id = ra.request_id
        JOIN stacks s ON s.id = rr.stack_id
        JOIN users u ON u.tg_id = rr.author_id
        WHERE ra.status = 'pending' AND rr.status = 'open'
    """, ())


async def increment_reminder(assignment_id: int):
    await execute("""
        UPDATE review_assignments
        SET reminder_count = reminder_count + 1, last_reminded = datetime('now')
        WHERE id = ?
    """, (assignment_id,))


async def get_reviews_by_release_date(release_date: str) -> list[dict]:
    """Все открытые/approved ревью с указанной датой релиза, с апрувами."""
    return await fetchall("""
        SELECT rr.*, s.name as stack_name, s.min_approvals,
               u.username as author_username, u.full_name as author_name
        FROM review_requests rr
        JOIN stacks s ON s.id = rr.stack_id
        JOIN users u ON u.tg_id = rr.author_id
        WHERE rr.release_date = ? AND rr.status IN ('open', 'approved')
        ORDER BY rr.created_at DESC
    """, (release_date,))


async def get_all_release_dates_with_reviews() -> list[dict]:
    """Список уникальных дат релизов у которых есть активные ревью."""
    return await fetchall("""
        SELECT DISTINCT release_date,
               COUNT(*) as total,
               SUM(CASE WHEN status = 'approved' THEN 1 ELSE 0 END) as approved_count
        FROM review_requests
        WHERE release_date != '' AND release_date IS NOT NULL
          AND status IN ('open', 'approved')
        GROUP BY release_date
        ORDER BY release_date ASC
    """, ())
