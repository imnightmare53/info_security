from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, List, Optional


class MessageStore:
    """
    Kalıcı (persistent) offline inbox.

    - Mesajlar inbox.json dosyasinda tutulur
    - Thread-safe (lock)
    - store() -> mesaja server-side id ekler ve kaydeder
    - fetch() -> mesajlari SILMEDEN döner (kullanıcı istemeden silinmez)
    - clear_with_peer() / delete_message() -> kullanıcı isterse silme
    """

    def __init__(self, file_path: str = "inbox.json") -> None:
        self.file_path = file_path
        self._lock = threading.Lock()
        self._boxes: Dict[str, List[Dict[str, Any]]] = self._load()

        # server-side message id counter (restart sonrası çakışmasın)
        self._next_id = self._load_next_id()

    # ----------------- Dosya islemleri -----------------
    def _load(self) -> Dict[str, List[Dict[str, Any]]]:
        if not os.path.exists(self.file_path):
            return {}

        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
                return {}
        except (json.JSONDecodeError, IOError):
            return {}

    def _save(self) -> None:
        # ✅ Atomic write: önce tmp dosyaya yaz, sonra replace
        tmp_path = self.file_path + ".tmp"
        os.makedirs(os.path.dirname(os.path.abspath(self.file_path)), exist_ok=True)

        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self._boxes, f, ensure_ascii=False, indent=2)

        # Windows dahil atomik değişim
        os.replace(tmp_path, self.file_path)

    def _load_next_id(self) -> int:
        """
        inbox.json içindeki en büyük message id'yi bulur
        ve bir sonraki id'yi döndürür.
        """
        try:
            max_id = 0
            for _, msgs in self._boxes.items():
                if not isinstance(msgs, list):
                    continue
                for m in msgs:
                    if not isinstance(m, dict):
                        continue
                    try:
                        mid = int(m.get("id", 0))
                    except Exception:
                        mid = 0
                    if mid > max_id:
                        max_id = mid
            return max_id + 1
        except Exception:
            return 1

    # ----------------- Inbox islemleri -----------------
    def store(self, username: str, message: Dict[str, Any]) -> Optional[int]:
        """
        username kullanicisina sifreli mesaji ekler.
        Mesaja server-side unique 'id' ekler.
        Return: message_id (int) veya None
        """
        if not username or not isinstance(message, dict):
            return None

        with self._lock:
            if username not in self._boxes or not isinstance(self._boxes.get(username), list):
                self._boxes[username] = []

            mid = self._next_id
            self._next_id += 1

            msg = dict(message)
            msg["id"] = mid

            self._boxes[username].append(msg)
            self._save()
            return mid

    def fetch(self, username: str) -> List[Dict[str, Any]]:
        """
        Kullaniciya ait tum mesajlari getirir.
        ✅ SILMEZ.
        """
        if not username:
            return []

        with self._lock:
            msgs = self._boxes.get(username, [])
            if not isinstance(msgs, list):
                return []
            return list(msgs)

    def peek(self, username: str) -> List[Dict[str, Any]]:
        return self.fetch(username)

    def count(self, username: str) -> int:
        if not username:
            return 0
        with self._lock:
            msgs = self._boxes.get(username, [])
            return len(msgs) if isinstance(msgs, list) else 0

    # ----------------- Silme islemleri (kullanıcı isterse) -----------------
    def delete_message(self, username: str, message_id: int) -> bool:
        if not username:
            return False

        with self._lock:
            msgs = self._boxes.get(username, [])
            if not isinstance(msgs, list):
                return False

            before = len(msgs)
            self._boxes[username] = [m for m in msgs if isinstance(m, dict) and m.get("id") != message_id]
            after = len(self._boxes[username])

            changed = (after != before)
            if changed:
                self._save()
            return changed

    def clear_with_peer(self, username: str, peer: str) -> None:
        if not username or not peer:
            return

        with self._lock:
            msgs = self._boxes.get(username, [])
            if not isinstance(msgs, list):
                return

            self._boxes[username] = [m for m in msgs if not (isinstance(m, dict) and m.get("from") == peer)]
            self._save()

    def clear_user(self, username: str) -> None:
        if not username:
            return
        with self._lock:
            self._boxes[username] = []
            self._save()

    def clear_all(self) -> None:
        with self._lock:
            self._boxes.clear()
            self._save()
