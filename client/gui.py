# client/gui.py
import sys
import os
import json
import base64
import threading
import queue
import time
import uuid

current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

import customtkinter as ctk
from customtkinter import CTkImage
from tkinter import filedialog, messagebox
from PIL import Image

from client.client_socket import ClientSocket
from client.stego_handler import encode_rgb, decode_rgb
from client.crypto_handler import CryptoHandler, derive_des_key_from_password

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class ClientApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Secure Chat - Client")
        self.geometry("420x580")

        # ---- Socket ----
        self.socket = ClientSocket()
        try:
            self.socket.connect()
        except Exception as e:
            messagebox.showerror("Hata", "Sunucuya baglanilamadi: %s" % e)

        # Only SEND is locked (receive is only in rx thread)
        self.send_lock = threading.Lock()

        # pending requests: req_id -> {"event": Event, "resp": dict}
        self.pending = {}
        self.pending_lock = threading.Lock()

        # incoming async messages -> GUI queue
        self.inbox_q = queue.Queue()

        # rx thread control
        self.rx_stop_event = threading.Event()
        self.rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
        self.rx_thread.start()

        # polling control (uses _rpc, does NOT read socket directly)
        self.poll_stop_event = threading.Event()
        self.poll_thread = None

        # ---- App state ----
        self.current_user = None
        self.current_password = None
        self.chat_partner = None
        self.on_users_screen = False
        self.unread_counts = {}               # {"ali": 2}
        self.chat_history = {}                # {"ali": [("Ben",".."), ("ali","..")]}
        self.seen_message_ids_by_partner = {}
        self.seen_client_msg_ids_by_partner = {}  # ✅ client-side dedup # {"ali": set([1,2,3])}
        self.hidden_before_id = {}            # {"ali": 10} -> local clear threshold
        self.last_seen_id = 0                 # global since_id

        # ---- UI refs ----
        self.register_image_label = None
        self.selected_register_image_path = None
        self.login_image_label = None
        self.selected_login_image_path = None
        self.users_scroll = None
        self.chat_area = None
        self.msg_entry = None

        # GUI queue drainer
        self.after(50, self._drain_inbox_queue)

        self.build_register_screen()

    # ---------------- Thread helpers ----------------
    def _ui(self, fn):
        self.after(0, fn)

    def _net(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    # ---------------- RPC core ----------------
    def _new_req_id(self):
        return uuid.uuid4().hex

    def _rpc(self, data, timeout=15.0):
        """
        Send request with req_id, wait response by req_id.
        IMPORTANT: Server must echo req_id in response.
        This function does NOT call receive_json().
        """
        req_id = self._new_req_id()
        data = dict(data)
        data["req_id"] = req_id

        ev = threading.Event()
        with self.pending_lock:
            self.pending[req_id] = {"event": ev, "resp": None}

        try:
            with self.send_lock:
                self.socket.send_json(data)
        except Exception as e:
            with self.pending_lock:
                self.pending.pop(req_id, None)
            raise e

        ok = ev.wait(timeout)
        with self.pending_lock:
            entry = self.pending.pop(req_id, None)

        if not ok or not entry or entry.get("resp") is None:
            raise TimeoutError("RPC timeout (req_id=%s)" % req_id)

        return entry["resp"]

    def _deliver_response(self, req_id, resp):
        with self.pending_lock:
            entry = self.pending.get(req_id)
            if not entry:
                return
            entry["resp"] = resp
            entry["event"].set()

    # ---------------- RX loop (ONLY place that reads socket) ----------------
    def _rx_loop(self):
        while not self.rx_stop_event.is_set():
            try:
                msg = self.socket.receive_json()
                if not msg:
                    continue

                # If response to a request:
                req_id = msg.get("req_id")
                if req_id:
                    self._deliver_response(req_id, msg)
                    continue

                # Otherwise treat as async push / message
                # You can standardize server push: {"type":"PUSH_MESSAGE", ...}
                self.inbox_q.put(msg)

            except Exception as e:
                print("[RX ERROR]:", e)
                time.sleep(0.3)

    # ---------------- Local state ----------------
    def _state_path(self):
        if not self.current_user:
            return None
        os.makedirs("client_state", exist_ok=True)
        return os.path.join("client_state", "%s_state.json" % self.current_user)

    def load_local_state(self):
        path = self._state_path()
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            self.hidden_before_id = {}
            h = data.get("hidden_before_id", {})
            if isinstance(h, dict):
                for k, v in h.items():
                    try:
                        self.hidden_before_id[str(k)] = int(v)
                    except Exception:
                        pass

            try:
                self.last_seen_id = int(data.get("last_seen_id", 0))
            except Exception:
                self.last_seen_id = 0

        except Exception:
            self.hidden_before_id = {}
            self.last_seen_id = 0

    def save_local_state(self):
        path = self._state_path()
        if not path:
            return
        try:
            data = {
                "hidden_before_id": self.hidden_before_id,
                "last_seen_id": self.last_seen_id
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---------------- Polling (background) ----------------
    def start_polling(self):
        if self.poll_thread and self.poll_thread.is_alive():
            return
        self.poll_stop_event.clear()
        self.poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self.poll_thread.start()

    def stop_polling(self):
        self.poll_stop_event.set()

    def _poll_loop(self):
        LIMIT = 200
        SLEEP_IDLE = 0.6      # normalde bekleme
        SLEEP_ON_ERROR = 0.8  # hata olursa biraz daha bekle

        while not self.poll_stop_event.is_set():
            if not self.current_user:
                time.sleep(SLEEP_IDLE)
                continue

            try:
                # burst-safe pagination:
                # LIMIT kadar geldiyse "hala var" demek -> hemen tekrar çek
                while not self.poll_stop_event.is_set():
                    resp = self._rpc({
                        "action": "FETCH_MESSAGES",
                        "username": self.current_user,
                        "since_id": self.last_seen_id,
                        "limit": LIMIT
                    }, timeout=15.0)

                    if not resp or resp.get("status") != "ok":
                        break

                    msgs = resp.get("messages", [])
                    if not isinstance(msgs, list) or not msgs:
                        break

                    max_mid = self.last_seen_id
                    for m in msgs:
                        if not isinstance(m, dict):
                            continue
                        self.inbox_q.put(m)
                        try:
                            mid = int(m.get("id", 0))
                            if mid > max_mid:
                                max_mid = mid
                        except Exception:
                            pass

                    # last_seen_id'yi batch sonunda güncelle (daha güvenli)
                    self.last_seen_id = max_mid

                    # LIMIT'ten az geldiyse backlog bitti
                    if len(msgs) < LIMIT:
                        break

                time.sleep(SLEEP_IDLE)

            except Exception as e:
                print("[POLL ERROR]:", e)
                time.sleep(SLEEP_ON_ERROR)


    # ---------------- Inbox queue -> GUI render ----------------
    def _drain_inbox_queue(self):
        try:
            while True:
                m = self.inbox_q.get_nowait()

                # --- normalize fields ---
                frm = m.get("from", "?")
                to = m.get("to", "")
                payload_b64 = m.get("payload_b64", "")
                mid = m.get("id")
                cmid = m.get("client_msg_id")  # ✅ dedup id (optional)

                # --- determine partner_key and bubble sender (incoming/outgoing) ---
                if self.current_user and frm == self.current_user:
                    # outgoing record (server sender log)
                    partner_key = to
                    bubble_sender = "Ben"
                else:
                    # incoming record
                    partner_key = frm
                    bubble_sender = frm

                # partner boşsa güvenli çık
                if not partner_key:
                    continue

                # --- local hide threshold ---
                hide_before = self.hidden_before_id.get(partner_key, 0)
                mid_int = None
                if mid is not None:
                    try:
                        mid_int = int(mid)
                        if mid_int <= hide_before:
                            continue
                    except Exception:
                        mid_int = None

                # --- dedup by client_msg_id first (fixes "same msg twice" even if ids differ) ---
                if cmid:
                    s_cmid = self.seen_client_msg_ids_by_partner.setdefault(partner_key, set())
                    if cmid in s_cmid:
                        continue
                    s_cmid.add(cmid)

                # --- dedup by server id (push + poll same id) ---
                seen_set = self.seen_message_ids_by_partner.setdefault(partner_key, set())
                if mid_int is not None:
                    if mid_int in seen_set:
                        continue
                    seen_set.add(mid_int)

                # --- decrypt ---
                try:
                    text = self.decrypt_with_my_key(payload_b64)
                except Exception:
                    text = "[decrypt failed]"

                # --- render / unread ---
                render_now = (self.chat_partner == partner_key and self.chat_area is not None)
                self.add_message_bubble(
                    bubble_sender,
                    text,
                    partner_key=partner_key,
                    save_history=True,
                    render_now=render_now
                )

                # --- commit last_seen_id AFTER we actually accepted the message ---
                if mid_int is not None and mid_int > self.last_seen_id:
                    self.last_seen_id = mid_int
                    # polling cursor varsa eşitle (kullanmıyorsan bu satırlar zarar vermez)
                    if hasattr(self, "poll_cursor_id") and self.poll_cursor_id < self.last_seen_id:
                        self.poll_cursor_id = self.last_seen_id

        except queue.Empty:
            pass

        self.after(50, self._drain_inbox_queue)


    # ---------------- UI utils ----------------
    def clear_screen(self):
        for widget in self.winfo_children():
            widget.destroy()

    # ---------------- Register UI ----------------
    def build_register_screen(self):
        self.stop_polling()
        self.clear_screen()
        self.selected_register_image_path = None

        frame = ctk.CTkFrame(self, corner_radius=15)
        frame.pack(padx=30, pady=30, fill="both", expand=True)

        ctk.CTkLabel(frame, text="KAYIT OL", font=("Arial", 24)).pack(pady=(15, 10))

        form_frame = ctk.CTkFrame(frame, fg_color="transparent")
        form_frame.pack(pady=(0, 10))

        ENTRY_W = 260

        ctk.CTkLabel(form_frame, text="Kullanici Adi").pack(anchor="w", pady=(0, 2))
        self.reg_username = ctk.CTkEntry(form_frame, width=ENTRY_W)
        self.reg_username.pack(anchor="w", pady=(0, 8))

        ctk.CTkLabel(form_frame, text="Parola").pack(anchor="w", pady=(0, 2))

        password_frame = ctk.CTkFrame(form_frame, fg_color="transparent")
        password_frame.pack(anchor="w")

        self.reg_password = ctk.CTkEntry(password_frame, show="*", width=ENTRY_W)
        self.reg_password.pack(anchor="w")

        self.reg_show_pw_var = ctk.BooleanVar(value=False)

        def toggle_register_password():
            self.reg_password.configure(show="" if self.reg_show_pw_var.get() else "*")

        ctk.CTkCheckBox(
            password_frame,
            text="Sifreyi goster",
            variable=self.reg_show_pw_var,
            command=toggle_register_password
        ).pack(anchor="w", pady=(4, 0))

        ctk.CTkButton(frame, text="Resim Yukle", command=self.select_register_image).pack(pady=(5, 5))
        self.register_image_label = ctk.CTkLabel(frame, text="")
        self.register_image_label.pack(pady=(2, 6))

        button_frame = ctk.CTkFrame(frame, fg_color="transparent")
        button_frame.pack(pady=10)
        button_frame.pack_propagate(False)
        button_frame.configure(width=300, height=110)

        ctk.CTkButton(button_frame, text="Kayit Ol", command=self.register, width=200).pack(pady=8)
        ctk.CTkButton(
            button_frame,
            text="Giris Yap",
            fg_color="gray30",
            command=self.build_login_screen,
            width=200
        ).pack()

    # ---------------- Login UI ----------------
    def build_login_screen(self):
        self.stop_polling()
        self.clear_screen()
        self.selected_login_image_path = None

        frame = ctk.CTkFrame(self, corner_radius=15)
        frame.pack(padx=30, pady=30, fill="both", expand=True)

        ctk.CTkLabel(frame, text="GIRIS YAP", font=("Arial", 24)).pack(pady=15)

        ctk.CTkLabel(frame, text="Kullanici Adi").pack()
        self.login_username = ctk.CTkEntry(frame, width=250)
        self.login_username.pack(pady=5)

        ctk.CTkButton(frame, text="Resim Yukle", command=self.select_login_image).pack(pady=10)
        self.login_image_label = ctk.CTkLabel(frame, text="")
        self.login_image_label.pack(pady=5)

        ctk.CTkButton(frame, text="Giris", command=self.login, width=200).pack(pady=15)
        ctk.CTkButton(frame, text="Kayit Ol", fg_color="gray30", command=self.build_register_screen, width=200).pack()

    # ---------------- Image select ----------------
    def select_register_image(self):
        path = filedialog.askopenfilename(filetypes=[("Image files", "*.png;*.jpg;*.jpeg")])
        if not path:
            return
        try:
            img = Image.open(path).convert("RGB")
            tmp_path = "selected_register_image.png"
            img.save(tmp_path, format="PNG")
            self.selected_register_image_path = tmp_path
            preview = CTkImage(light_image=img, size=(150, 150))
            self.register_image_label.configure(image=preview, text="")
            self.register_image_label.image = preview
        except Exception as e:
            messagebox.showerror("Hata", "Resim yuklenemedi: %s" % e)

    def select_login_image(self):
        path = filedialog.askopenfilename(filetypes=[("Image files", "*.png;*.jpg;*.jpeg")])
        if not path:
            return
        try:
            img = Image.open(path).convert("RGB")
            tmp_path = "selected_login_image.png"
            img.save(tmp_path, format="PNG")
            self.selected_login_image_path = tmp_path
            preview = CTkImage(light_image=img, size=(150, 150))
            self.login_image_label.configure(image=preview, text="")
            self.login_image_label.image = preview
        except Exception as e:
            messagebox.showerror("Hata", "Resim yuklenemedi: %s" % e)

    # ---------------- Register (thread) ----------------
    def register(self):
        username = (self.reg_username.get() or "").strip()
        password = (self.reg_password.get() or "").strip()

        if not username:
            messagebox.showerror("Hata", "Kullanici adi bos olamaz")
            return
        if not password:
            messagebox.showerror("Hata", "Parola bos olamaz")
            return
        if not self.selected_register_image_path:
            messagebox.showerror("Hata", "Lutfen bir resim secin")
            return

        def worker():
            try:
                tmp_dir = os.path.join(current_dir, "clientphotos_tmp")
                os.makedirs(tmp_dir, exist_ok=True)

                small_in_path = os.path.join(tmp_dir, "%s_in.png" % username)
                img = Image.open(self.selected_register_image_path).convert("RGB")
                img.thumbnail((512, 512))
                img.save(small_in_path, format="PNG")

                out_path = os.path.join(tmp_dir, "%s_register.png" % username)
                encode_rgb(small_in_path, password, out_path)

                with open(out_path, "rb") as f:
                    image_bytes = f.read()

                resp = self._rpc({
                    "action": "REGISTER",
                    "username": username,
                    "image_b64": base64.b64encode(image_bytes).decode("utf-8")
                }, timeout=20.0)

                def done():
                    if resp and resp.get("status") == "ok":
                        messagebox.showinfo("Basarili", "Kayit olundu!")
                        self.build_login_screen()
                        return

                    code = (resp or {}).get("code")
                    msg = (resp or {}).get("message", "Kayit basarisiz")

                    if code == "USERNAME_TAKEN":
                        messagebox.showerror("Kullanici adi dolu", msg)
                        self.reg_username.focus()
                        self.reg_username.select_range(0, "end")
                    else:
                        messagebox.showerror("Hata", msg)

                self._ui(done)

            except Exception as e:
                self._ui(lambda: messagebox.showerror("Hata", "Kayit hatasi: %s" % e))

        self._net(worker)

    # ---------------- Login (thread) ----------------
    def login(self):
        username = (self.login_username.get() or "").strip()
        if not username or not self.selected_login_image_path:
            messagebox.showerror("Hata", "Kullanici adi ve resim yukleyin.")
            return

        def worker():
            try:
                pw = decode_rgb(self.selected_login_image_path)
                pw = (pw or "").replace("\x00", "").replace("\r", "").replace("\n", "").strip()
                self.current_password = pw

                with open(self.selected_login_image_path, "rb") as f:
                    image_bytes = f.read()

                resp = self._rpc({
                    "action": "LOGIN",
                    "username": username,
                    "image_b64": base64.b64encode(image_bytes).decode("utf-8")
                }, timeout=20.0)

                def done():
                    if resp and resp.get("status") == "ok":
                        messagebox.showinfo("Giris", "Login basarili.")
                        self.current_user = username
                        self.load_local_state()
                        self.build_users_screen()
                    else:
                        messagebox.showerror("Giris", "Login basarisiz: %s" % resp)

                self._ui(done)

            except Exception as e:
                self._ui(lambda: messagebox.showerror("Hata", "Login hatasi: %s" % e))

        self._net(worker)

    # ---------------- Users Screen ----------------
    def build_users_screen(self):
        self.clear_screen()
        self.chat_partner = None
        self.chat_area = None
        self.on_users_screen = True 
        frame = ctk.CTkFrame(self, corner_radius=15)
        frame.pack(padx=20, pady=20, fill="both", expand=True)

        ctk.CTkLabel(frame, text="Hos geldin, %s" % self.current_user, font=("Arial", 18)).pack(pady=10)
        ctk.CTkButton(frame, text="Kullanicilari Yenile", command=self.refresh_users, width=200).pack(pady=5)

        self.users_scroll = ctk.CTkScrollableFrame(frame, height=360)
        self.users_scroll.pack(fill="both", expand=True, padx=10, pady=10)

        ctk.CTkButton(frame, text="Cikis", fg_color="gray30", command=self.logout, width=200).pack(pady=5)

        self.refresh_users()
        self.start_polling()

    def refresh_users(self):
        if self.users_scroll is None:
            return

        for w in self.users_scroll.winfo_children():
            w.destroy()

        def worker():
            try:
                resp = self._rpc({
                    "action": "LIST_USERS",
                    "username": self.current_user
                }, timeout=15.0)

                def done():
                    for w in self.users_scroll.winfo_children():
                        w.destroy()

                    if not resp or resp.get("status") != "ok":
                        ctk.CTkLabel(self.users_scroll, text="Liste alinamadi: %s" % resp).pack(pady=10)
                        return

                    users = resp.get("users", [])
                    if not users:
                        ctk.CTkLabel(self.users_scroll, text="Baska kullanici yok.").pack(pady=10)
                        return

                    for u in users:
                        uname = u.get("username", "")
                        is_online = bool(u.get("online", False))
                        if uname == self.current_user:
                            continue

                        fg = "#2ecc71" if is_online else "#2b2b2b"
                        hover = "#27ae60" if is_online else "#3a3a3a"

                        count = self.unread_counts.get(uname, 0)
                        label = uname if count == 0 else "%s  🔴(%d)" % (uname, count)

                        ctk.CTkButton(
                            self.users_scroll,
                            text=label,
                            fg_color=fg,
                            hover_color=hover,
                            text_color="white",
                            command=lambda x=uname: self.open_chat(x)
                        ).pack(fill="x", padx=10, pady=4)

                self._ui(done)

            except Exception as e:
                self._ui(lambda: ctk.CTkLabel(self.users_scroll, text="Hata: %s" % e).pack(pady=10))

        self._net(worker)

    # ---------------- Chat ----------------
    def open_chat(self, other_user):
        self.chat_partner = other_user
        self.unread_counts[other_user] = 0
        self.seen_message_ids_by_partner.setdefault(other_user, set())
        self.hidden_before_id.setdefault(other_user, 0)
        self.build_chat_screen()

    def build_chat_screen(self):
        self.clear_screen()
        self.on_users_screen = False  # ❌ USERS SCREEN DEĞİL
        frame = ctk.CTkFrame(self, corner_radius=15)
        frame.pack(padx=20, pady=20, fill="both", expand=True)

        top = ctk.CTkFrame(frame)
        top.pack(fill="x", padx=10, pady=(10, 5))

        ctk.CTkLabel(top, text="Chat: %s" % self.chat_partner, font=("Arial", 18)).pack(side="left")
        ctk.CTkButton(top, text="Sil", fg_color="#8B0000", command=self.clear_chat, width=60).pack(side="right", padx=(5, 0))
        ctk.CTkButton(top, text="Geri", fg_color="gray30", command=self.build_users_screen, width=60).pack(side="right")

        self.chat_area = ctk.CTkScrollableFrame(frame, height=380)
        self.chat_area.pack(fill="both", expand=True, padx=10, pady=10)

        for sender, text in self.chat_history.get(self.chat_partner, []):
            self._render_bubble(sender, text)

        bottom = ctk.CTkFrame(frame)
        bottom.pack(fill="x", padx=10, pady=(0, 10))

        self.msg_entry = ctk.CTkEntry(bottom, placeholder_text="Mesaj yaz...")
        self.msg_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))

        ctk.CTkButton(bottom, text="Gonder", command=self.send_chat_message, width=100).pack(side="right")

        self.fetch_and_show_messages()
        self.start_polling()
    def fetch_and_show_messages(self):
        if not self.current_user or not self.chat_partner:
            return

        partner = self.chat_partner

        def worker():
            try:
                resp = self._rpc({
                    "action": "FETCH_MESSAGES",
                    "username": self.current_user,
                    "since_id": 0,
                    "limit": 1000
                }, timeout=15.0)
                def done():
                    if not resp or resp.get("status") != "ok":
                        return

                    me = self.current_user
                    peer = partner
                    for m in resp.get("messages", []):
                        if not isinstance(m, dict):
                            continue

                        frm = m.get("from", "")
                        to = m.get("to", "")

                        # ✅ sadece peer ile olan konuşma (iki yönlü)
                        is_conv = (frm == peer and to == me) or (frm == me and to == peer)
                        if not is_conv:
                            continue

                        self.inbox_q.put(m)

                        try:
                            mid = int(m.get("id", 0))
                            if mid > self.last_seen_id:
                                self.last_seen_id = mid
                        except Exception:
                            pass

                self._ui(done)

            except Exception as e:
                print("[FETCH ERROR]:", e)

        self._net(worker)




    # ---------------- Render ----------------
    def _render_bubble(self, sender, text):
        if not self.chat_area:
            return

        is_me = (sender == "Ben")
        ME_BUBBLE = "#2563eb"
        OTHER_BUBBLE = "#374151"

        row = ctk.CTkFrame(self.chat_area, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=3)

        bubble = ctk.CTkFrame(row, corner_radius=14, fg_color=(ME_BUBBLE if is_me else OTHER_BUBBLE))
        bubble.pack(side=("right" if is_me else "left"), padx=6)

        name = "Sen" if is_me else sender
        ctk.CTkLabel(bubble, text=name, text_color="#d1d5db", font=("Arial", 11)).pack(anchor="w", padx=10, pady=(6, 0))
        ctk.CTkLabel(bubble, text=text, justify="left", wraplength=240, text_color="white").pack(anchor="w", padx=10, pady=(2, 6))

        self.after(50, lambda: self.chat_area._parent_canvas.yview_moveto(1.0))

    def add_message_bubble(self, sender, text, partner_key, save_history=True, render_now=True):
        if save_history:
            self.chat_history.setdefault(partner_key, []).append((sender, text))

        if render_now and self.chat_partner == partner_key and self.chat_area is not None:
            self._render_bubble(sender, text)
        else:
            # 🔴 unread artır
            self.unread_counts[partner_key] = self.unread_counts.get(partner_key, 0) + 1

            # ✅ users screen açıksa otomatik yenile
            if self.on_users_screen:
                self.after(0, self.refresh_users)


    # ---------------- Crypto ----------------
    def _make_crypto(self):
        key = derive_des_key_from_password(self.current_password)
        return CryptoHandler(key)

    def encrypt_with_my_key(self, plaintext):
        ch = self._make_crypto()
        ct = ch.encrypt(plaintext)
        return base64.b64encode(ct).decode("utf-8")

    def decrypt_with_my_key(self, payload_b64):
        ch = self._make_crypto()
        ct = base64.b64decode(payload_b64)
        return ch.decrypt(ct)

    # ---------------- Send message (thread) ----------------
    def send_chat_message(self):
        msg = self.msg_entry.get().strip() if self.msg_entry else ""
        if not msg:
            return
        if not self.current_user or not self.chat_partner:
            messagebox.showerror("Hata", "Chat alicisi secili degil.")
            return

        partner = self.chat_partner

        # ✅ client-side unique message id (dedup için)
        client_msg_id = uuid.uuid4().hex

        # UI aninda guncelle (optimistic render)
        self.msg_entry.delete(0, "end")
        self.add_message_bubble(
            "Ben",
            msg,
            partner_key=partner,
            save_history=True,
            render_now=True
        )

        # ✅ bu mesajı local dedup set'ine hemen ekle
        self.seen_client_msg_ids_by_partner \
            .setdefault(partner, set()) \
            .add(client_msg_id)

        def worker():
            try:
                payload_b64 = self.encrypt_with_my_key(msg)

                resp = self._rpc({
                    "action": "SEND_MESSAGE",
                    "from": self.current_user,
                    "to": partner,
                    "payload_b64": payload_b64,
                    "client_msg_id": client_msg_id   # ✅ server + push + sender-log için
                }, timeout=15.0)

                if not resp or resp.get("status") != "ok":
                    self._ui(
                        lambda: messagebox.showerror(
                            "Hata",
                            "Mesaj gonderilemedi: %s" % resp
                        )
                    )

            except Exception as e:
                self._ui(
                    lambda: messagebox.showerror(
                        "Hata",
                        "Mesaj gonderilemedi: %s" % e
                    )
                )

        self._net(worker)

    # ---------------- Logout / Clear ----------------
    def logout(self):
        self.stop_polling()
        try:
            if self.current_user:
                self.save_local_state()
                try:
                    _ = self._rpc({
                        "action": "LOGOUT",
                        "username": self.current_user
                    }, timeout=10.0)
                except Exception:
                    pass
        finally:
            self.current_user = None
            self.current_password = None
            self.on_users_screen = False
            self.chat_partner = None
            self.chat_area = None
            self.last_seen_id = 0
            self.build_login_screen()

    def clear_chat(self):
        if not self.chat_partner:
            return
        if not messagebox.askyesno("Onay", "Bu cihazdaki sohbet gecmisini silmek istiyor musun?"):
            return

        partner = self.chat_partner

        seen_set = self.seen_message_ids_by_partner.get(partner, set())
        max_seen = 0
        for x in seen_set:
            try:
                xi = int(x)
                if xi > max_seen:
                    max_seen = xi
            except Exception:
                pass

        if max_seen > 0:
            self.hidden_before_id[partner] = max_seen
            self.save_local_state()

        self.chat_history[partner] = []
        self.unread_counts[partner] = 0

        if self.chat_area:
            for w in self.chat_area.winfo_children():
                w.destroy()

    # ---------------- App close ----------------
    def on_close(self):
        try:
            self.stop_polling()
            self.rx_stop_event.set()
        except Exception:
            pass
        self.destroy()


if __name__ == "__main__":
    app = ClientApp()
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()
