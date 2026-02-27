from models.database import fetchone, fetchall, execute


async def create_stack(name: str, min_approvals: int = 2,
                       reminder_interval_h: int = 4, reminder_max: int = 3,
                       quiet_start: int = 22, quiet_end: int = 9) -> int:
    return await execute(
        """INSERT INTO stacks (name, min_approvals, reminder_interval_h, reminder_max, quiet_start, quiet_end)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (name, min_approvals, reminder_interval_h, reminder_max, quiet_start, quiet_end)
    )


async def get_stack(stack_id: int) -> dict | None:
    return await fetchone("SELECT * FROM stacks WHERE id = ?", (stack_id,))


async def get_stack_by_name(name: str) -> dict | None:
    return await fetchone("SELECT * FROM stacks WHERE name = ?", (name,))


async def get_all_stacks() -> list[dict]:
    return await fetchall("SELECT * FROM stacks ORDER BY name")


async def update_stack(stack_id: int, **kwargs):
    allowed = {"min_approvals", "reminder_interval_h", "reminder_max", "quiet_start", "quiet_end", "name"}
    fields = {k: v for k, v in kwargs.items() if k in allowed}
    if not fields:
        return
    set_clause = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [stack_id]
    await execute(f"UPDATE stacks SET {set_clause} WHERE id = ?", values)


async def delete_stack(stack_id: int):
    await execute("DELETE FROM user_stacks WHERE stack_id = ?", (stack_id,))
    await execute("DELETE FROM stacks WHERE id = ?", (stack_id,))
