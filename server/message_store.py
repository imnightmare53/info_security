import json
import os
import threading
from typing import Dict, Any, List, Optional


class MessageStore:
    """
    inbox.json format (öneri):
    {
      "_next_id": 123,
      "inbox": {
        "ali": [
          {"id": 1, "from": "veli", "payload_b64": "..."},
          ...
        ],
        "veli": [...]
      }
    }
    """

    def __init__(self, file_path: str):
        self.file_path = file_path
        self._lock = threading.Lock()
        self._data = self._load()

        # garanti alanlar
        if not isinstance(self._data, dict):
            self._data = {}
        if "inbox" not in self._data or not isinstance(self._data.get("inbox"), dict):
            self._data["inbox"] = {}
        if "_next_id" not in self._data:
            self._data["_next_id"] = 1

        self._save()

    def _load(self) -> Dict[str, Any]:
        if not os.path.exists(self.file_path):
            return {"_next_id": 1, "inbox": {}}
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"_next_id": 1, "inbox": {}}

    def _save(self) -> None:
        tmp = self.file_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.file_path)

    def store(self, username: str, msg: Dict[str, Any]) -> int:
        with self._lock:
            mid = int(self._data.get("_next_id", 1))
            self._data["_next_id"] = mid + 1

            rec = dict(msg)
            rec["id"] = mid

            inbox = self._data["inbox"]
            inbox.setdefault(username, [])
            inbox[username].append(rec)

            self._save()
            return mid

    def peek(self, username: str) -> List[Dict[str, Any]]:
        with self._lock:
            inbox = self._data.get("inbox", {})
            msgs = inbox.get(username, [])
            return list(msgs) if isinstance(msgs, list) else []

    def peek_since(self, username: str, since_id: int, limit: int = 200) -> List[Dict[str, Any]]:
        since_id = int(since_id or 0)
        limit = int(limit or 200)

        with self._lock:
            inbox = self._data.get("inbox", {})
            msgs = inbox.get(username, [])
            if not isinstance(msgs, list) or not msgs:
                return []

            out = []
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                try:
                    mid = int(m.get("id", 0))
                except Exception:
                    continue
                if mid > since_id:
                    out.append(m)

            out.sort(key=lambda x: int(x.get("id", 0)))

            if limit > 0:
                out = out[:limit]   # ✅ en eski yeni mesajlardan başla

            return list(out)

    def clear_with_peer(self, username: str, peer: str) -> None:
        with self._lock:
            inbox = self._data.get("inbox", {})
            msgs = inbox.get(username, [])
            if not isinstance(msgs, list) or not msgs:
                return

            kept = []
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                frm = str(m.get("from", ""))
                to = str(m.get("to", ""))
                # peer ile olan konuşmayı sil: (peer -> user) veya (user -> peer)
                if frm == peer or to == peer:
                    continue
                kept.append(m)

            inbox[username] = kept
            self._save()
