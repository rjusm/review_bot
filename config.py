import os
from dataclasses import dataclass


@dataclass
class Config:
    BOT_TOKEN: str = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
    GROUP_CHAT_ID: int = int(os.getenv("GROUP_CHAT_ID", "0"))  # ID общего чата команды
    DB_PATH: str = os.getenv("DB_PATH", "review_bot.db")
    ADMIN_IDS: list[int] = None  # Заполняется из БД

    def __post_init__(self):
        self.ADMIN_IDS = [
            int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()
        ]
