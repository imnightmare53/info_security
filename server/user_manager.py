# server/user_manager.py
import json
import os
from typing import Dict
from . import config

class UserManager:
    def __init__(self, file_path: str = None):
        self.file_path = file_path or config.USERS_FILE
        self.users: Dict[str, Dict[str, str]] = self._load()

    def _load(self) -> dict:
        if not os.path.exists(self.file_path):
            return {}
        with open(self.file_path, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except json.JSONDecodeError:
                return {}

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.file_path) or ".", exist_ok=True)
        with open(self.file_path, "w", encoding="utf-8") as f:
            json.dump(self.users, f, ensure_ascii=False, indent=2)

    def register(self, username: str, password: str) -> None:
        if username in self.users:
            raise ValueError("Username already exists")
        self.users[username] = {"password": password}
        self._save()

    def check_credentials(self, username: str, password: str) -> bool:
        u = self.users.get(username)
        if not u:
            return False
        return u.get("password") == password

    def user_exists(self, username: str) -> bool:
        return username in self.users

    def get_all_users(self) -> list:
        return list(self.users.keys())
