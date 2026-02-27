from models.database import fetchone, fetchall, execute


async def get_or_create_user(tg_id: int, username: str, full_name: str) -> dict:
    user = await fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
    if not user:
        await execute(
            "INSERT OR IGNORE INTO users (tg_id, username, full_name) VALUES (?, ?, ?)",
            (tg_id, username, full_name)
        )
        user = await fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
    return user


async def get_user(tg_id: int) -> dict | None:
    return await fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))


async def set_admin(tg_id: int, is_admin: bool):
    await execute("UPDATE users SET is_admin = ? WHERE tg_id = ?", (int(is_admin), tg_id))


async def is_admin(tg_id: int) -> bool:
    user = await fetchone("SELECT is_admin FROM users WHERE tg_id = ?", (tg_id,))
    return bool(user and user["is_admin"])


async def get_all_users() -> list[dict]:
    return await fetchall("SELECT * FROM users ORDER BY full_name")


async def assign_stack_to_user(user_id: int, stack_id: int):
    await execute(
        "INSERT OR IGNORE INTO user_stacks (user_id, stack_id) VALUES (?, ?)",
        (user_id, stack_id)
    )


async def remove_stack_from_user(user_id: int, stack_id: int):
    await execute(
        "DELETE FROM user_stacks WHERE user_id = ? AND stack_id = ?",
        (user_id, stack_id)
    )


async def get_user_stacks(user_id: int) -> list[dict]:
    return await fetchall("""
        SELECT s.* FROM stacks s
        JOIN user_stacks us ON us.stack_id = s.id
        WHERE us.user_id = ?
    """, (user_id,))


async def get_reviewers_for_stack(stack_id: int) -> list[dict]:
    """Возвращает ревьюеров стека с количеством открытых ревью (для сортировки по загрузке)"""
    return await fetchall("""
        SELECT u.*,
               COUNT(ra.id) as open_reviews
        FROM users u
        JOIN user_stacks us ON us.user_id = u.tg_id
        LEFT JOIN review_assignments ra ON ra.reviewer_id = u.tg_id
            AND ra.status = 'pending'
        WHERE us.stack_id = ?
        GROUP BY u.tg_id
        ORDER BY open_reviews ASC
    """, (stack_id,))
