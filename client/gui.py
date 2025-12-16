# gui.py
import sys
import os
import json
import shutil
import base64
import threading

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

        self.socket = ClientSocket()
        try:
            self.socket.connect()
        except Exception as e:
            messagebox.showerror("Hata", f"Sunucuya baglanilamadi: {e}")

        self.socket_lock = threading.Lock()

        self.current_user = None
        self.current_password = None
        self.chat_partner = None

        self.unread_counts = {}   # {"ali": 2}
        self.chat_history = {}    # {"ali": [("Ben",".."), ("ali","..")]}

        # partner based duplicate protection: {"Mahmut": set([1,2])}
        self.seen_message_ids_by_partner = {}

        # local-only delete behavior:
        # if user clears chat with X, we will hide messages from X up to this id
        # {"Mahmut": 15, "Ahmet": 40}
        self.hidden_before_id = {}

        self.register_image_label = None
        self.selected_register_image_path = None

        self.login_image_label = None
        self.selected_login_image_path = None

        self.users_scroll = None
        self.chat_area = None
        self.msg_entry = None

        self.polling_enabled = False

        self.build_register_screen()

    # ---------------- LOCAL STATE (persist hide thresholds) ----------------
    def _state_path(self):
        # one file per logged-in user
        if not self.current_user:
            return None
        os.makedirs("client_state", exist_ok=True)
        return os.path.join("client_state", f"{self.current_user}_state.json")

    def load_local_state(self):
        path = self._state_path()
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                h = data.get("hidden_before_id", {})
                if isinstance(h, dict):
                    # values must be int-ish
                    fixed = {}
                    for k, v in h.items():
                        try:
                            fixed[str(k)] = int(v)
                        except Exception:
                            pass
                    self.hidden_before_id = fixed
        except Exception:
            # ignore corrupt state
            self.hidden_before_id = {}

    def save_local_state(self):
        path = self._state_path()
        if not path:
            return
        try:
            data = {"hidden_before_id": self.hidden_before_id}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---------------- POLLING ----------------
    def start_polling(self):
        if self.polling_enabled:
            return
        self.polling_enabled = True
        self.after(1000, self.poll_messages)

    def stop_polling(self):
        self.polling_enabled = False

    def poll_messages(self):
        """
        Server: FETCH_MESSAGES username -> returns ALL inbox messages (does not delete).
        Client: partner-based duplicate filter + local hide threshold + no UI render when chat not open.
        """
        if not self.polling_enabled or not self.current_user:
            self.after(1000, self.poll_messages)
            return

        try:
            with self.socket_lock:
                self.socket.fetch_messages(self.current_user)
                resp = self.socket.receive_json()

            if resp and resp.get("status") == "ok":
                for m in resp.get("messages", []):
                    if not isinstance(m, dict):
                        continue

                    frm = m.get("from", "?")
                    payload_b64 = m.get("payload_b64", "")
                    mid = m.get("id")

                    # --- local hide: if user cleared chat locally, ignore old messages forever (for this device)
                    hide_before = self.hidden_before_id.get(frm, 0)
                    mid_int = None
                    if mid is not None:
                        try:
                            mid_int = int(mid)
                            if mid_int <= hide_before:
                                continue
                        except Exception:
                            # if id is broken, do not hide by threshold
                            mid_int = None

                    # --- partner-based duplicate protection
                    seen_set = self.seen_message_ids_by_partner.setdefault(frm, set())
                    if mid_int is not None:
                        if mid_int in seen_set:
                            continue
                        seen_set.add(mid_int)

                    try:
                        text = self.decrypt_with_my_key(payload_b64)
                    except Exception:
                        text = "[decrypt failed]"

                    # render only if chat is open with that partner
                    render_now = (self.chat_partner == frm and self.chat_area is not None)

                    self.add_message_bubble(
                        sender=frm,
                        text=text,
                        partner_key=frm,
                        save_history=True,
                        render_now=render_now
                    )

        except Exception as e:
            print("POLL ERROR:", e)

        self.after(1000, self.poll_messages)

    # ---------------- FETCH (when chat opens) ----------------
    def fetch_and_show_messages(self):
        """
        One-time sync when chat opens.
        Uses hide threshold + duplicate filter.
        """
        if not self.current_user:
            return

        try:
            with self.socket_lock:
                self.socket.fetch_messages(self.current_user)
                resp = self.socket.receive_json()

            if resp and resp.get("status") == "ok":
                for m in resp.get("messages", []):
                    if not isinstance(m, dict):
                        continue

                    frm = m.get("from", "?")
                    payload_b64 = m.get("payload_b64", "")
                    mid = m.get("id")

                    # only render active chat partner
                    if self.chat_partner and frm != self.chat_partner:
                        continue

                    # local hide threshold
                    hide_before = self.hidden_before_id.get(frm, 0)
                    mid_int = None
                    if mid is not None:
                        try:
                            mid_int = int(mid)
                            if mid_int <= hide_before:
                                continue
                        except Exception:
                            mid_int = None

                    # duplicate filter
                    seen_set = self.seen_message_ids_by_partner.setdefault(frm, set())
                    if mid_int is not None:
                        if mid_int in seen_set:
                            continue
                        seen_set.add(mid_int)

                    try:
                        text = self.decrypt_with_my_key(payload_b64)
                    except Exception:
                        text = "[decrypt failed]"

                    self.add_message_bubble(
                        sender=frm,
                        text=text,
                        partner_key=frm,
                        save_history=True,
                        render_now=(self.chat_area is not None)
                    )

        except Exception as e:
            print("FETCH ERROR:", e)

    # ---------------- UTILS ----------------
    def clear_screen(self):
        for widget in self.winfo_children():
            widget.destroy()

    # ---------------- REGISTER SCREEN ----------------
    def build_register_screen(self):
        self.stop_polling()
        self.clear_screen()
        self.selected_register_image_path = None

        frame = ctk.CTkFrame(self, corner_radius=15)
        frame.pack(padx=30, pady=30, fill="both", expand=True)

        ctk.CTkLabel(frame, text="KAYIT OL", font=("Arial", 24)).pack(pady=15)

        ctk.CTkLabel(frame, text="Kullanici Adi").pack()
        self.reg_username = ctk.CTkEntry(frame, width=250)
        self.reg_username.pack(pady=5)

        ctk.CTkLabel(frame, text="Parola").pack()
        self.reg_password = ctk.CTkEntry(frame, show="*", width=250)
        self.reg_password.pack(pady=5)

        ctk.CTkButton(frame, text="Resim Yukle", command=self.select_register_image).pack(pady=10)

        self.register_image_label = ctk.CTkLabel(frame, text="")
        self.register_image_label.pack(pady=5)

        ctk.CTkButton(frame, text="Kayit Ol", command=self.register, width=200).pack(pady=15)

        ctk.CTkButton(
            frame,
            text="Giris Yap",
            fg_color="gray30",
            command=self.build_login_screen,
            width=200
        ).pack()

    # ---------------- LOGIN SCREEN ----------------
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

        ctk.CTkButton(
            frame,
            text="Kayit Ol",
            fg_color="gray30",
            command=self.build_register_screen,
            width=200
        ).pack()

    # ---------------- IMAGE SELECT ----------------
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
            messagebox.showerror("Hata", f"Resim yuklenemedi: {e}")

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
            messagebox.showerror("Hata", f"Resim yuklenemedi: {e}")

    # ---------------- REGISTER ----------------
    def register(self):
        username = self.reg_username.get().strip()
        password = self.reg_password.get()

        if not username or not password or not self.selected_register_image_path:
            messagebox.showerror("Hata", "Tum alanlari doldurun.")
            return

        tmp_stego_path = None
        try:
            os.makedirs("clientphotos_tmp", exist_ok=True)
            tmp_stego_path = os.path.join("clientphotos_tmp", f"{username}_stego.png")

            encode_rgb(self.selected_register_image_path, password, tmp_stego_path)

            save_path = filedialog.asksaveasfilename(
                defaultextension=".png",
                initialfile=f"{username}.png",
                filetypes=[("PNG", "*.png")]
            )
            if not save_path:
                messagebox.showwarning("Uyari", "LSB'li resim kaydedilmedi. Kayit iptal edildi.")
                return

            shutil.copyfile(tmp_stego_path, save_path)

            with open(save_path, "rb") as f:
                image_bytes = f.read()

            with self.socket_lock:
                self.socket.send_register(username, image_bytes)
                resp = self.socket.receive_json()

            if resp and resp.get("status") == "ok":
                messagebox.showinfo("Kayit", f"Kayit basarili.\nLSB'li resim:\n{save_path}")
                self.build_login_screen()
            else:
                messagebox.showerror("Kayit", f"Kayit cevabi: {resp}")

        except Exception as e:
            messagebox.showerror("Hata", f"Register hatasi: {e}")
        finally:
            if tmp_stego_path and os.path.exists(tmp_stego_path):
                try:
                    os.remove(tmp_stego_path)
                except Exception:
                    pass

    # ---------------- LOGIN ----------------
    def login(self):
        username = self.login_username.get().strip()
        if not username or not self.selected_login_image_path:
            messagebox.showerror("Hata", "Kullanici adi ve resim yukleyin.")
            return

        try:
            pw = decode_rgb(self.selected_login_image_path)
            pw = (pw or "").replace("\x00", "").replace("\r", "").replace("\n", "").strip()
            self.current_password = pw

            with open(self.selected_login_image_path, "rb") as f:
                image_bytes = f.read()

            with self.socket_lock:
                self.socket.send_login(username, image_bytes)
                resp = self.socket.receive_json()

            if resp and resp.get("status") == "ok":
                messagebox.showinfo("Giris", "Login basarili.")
                self.current_user = username

                # load per-user local delete state
                self.load_local_state()

                self.build_users_screen()
            else:
                messagebox.showerror("Giris", f"Login basarisiz: {resp}")

        except Exception as e:
            messagebox.showerror("Hata", f"Login hatasi: {e}")

    # ---------------- USERS SCREEN ----------------
    def build_users_screen(self):
        self.clear_screen()
        self.chat_partner = None
        self.chat_area = None

        frame = ctk.CTkFrame(self, corner_radius=15)
        frame.pack(padx=20, pady=20, fill="both", expand=True)

        ctk.CTkLabel(frame, text=f"Hos geldin, {self.current_user}", font=("Arial", 18)).pack(pady=10)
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

        try:
            with self.socket_lock:
                self.socket.send_list_users(self.current_user)
                resp = self.socket.receive_json()

            if not resp or resp.get("status") != "ok":
                ctk.CTkLabel(self.users_scroll, text=f"Liste alinamadi: {resp}").pack(pady=10)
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

                if is_online:
                    fg = "#2ecc71"
                    hover = "#27ae60"
                else:
                    fg = "#2b2b2b"
                    hover = "#3a3a3a"

                count = self.unread_counts.get(uname, 0)
                label = uname if count == 0 else f"{uname}  🔴({count})"

                ctk.CTkButton(
                    self.users_scroll,
                    text=label,
                    fg_color=fg,
                    hover_color=hover,
                    text_color="white",
                    command=lambda x=uname: self.open_chat(x)
                ).pack(fill="x", padx=10, pady=4)

        except Exception as e:
            ctk.CTkLabel(self.users_scroll, text=f"Hata: {e}").pack(pady=10)

    # ---------------- CHAT ----------------
    def open_chat(self, other_user):
        self.chat_partner = other_user
        self.unread_counts[other_user] = 0

        # ensure partner structures exist
        self.seen_message_ids_by_partner.setdefault(other_user, set())
        self.hidden_before_id.setdefault(other_user, 0)

        if self.users_scroll is not None:
            self.refresh_users()

        self.build_chat_screen()

    def build_chat_screen(self):
        self.clear_screen()

        frame = ctk.CTkFrame(self, corner_radius=15)
        frame.pack(padx=20, pady=20, fill="both", expand=True)

        top = ctk.CTkFrame(frame)
        top.pack(fill="x", padx=10, pady=(10, 5))

        ctk.CTkLabel(top, text=f"Chat: {self.chat_partner}", font=("Arial", 18)).pack(side="left")
        ctk.CTkButton(top, text="Sil", fg_color="#8B0000", command=self.clear_chat, width=60).pack(side="right", padx=(5, 0))
        ctk.CTkButton(top, text="Geri", fg_color="gray30", command=self.back_to_users, width=60).pack(side="right")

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

    def back_to_users(self):
        self.build_users_screen()

    def _render_bubble(self, sender: str, text: str):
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

    def add_message_bubble(self, sender: str, text: str, partner_key: str, save_history=True, render_now=True):
        if save_history:
            self.chat_history.setdefault(partner_key, []).append((sender, text))

        if render_now and self.chat_partner == partner_key and self.chat_area is not None:
            self._render_bubble(sender, text)
        else:
            self.unread_counts[partner_key] = self.unread_counts.get(partner_key, 0) + 1
            if self.users_scroll is not None:
                self.refresh_users()

    # ---------------- CRYPTO ----------------
    def _make_crypto(self):
        key = derive_des_key_from_password(self.current_password)
        return CryptoHandler(key)

    def encrypt_with_my_key(self, plaintext: str) -> str:
        ch = self._make_crypto()
        ct = ch.encrypt(plaintext)
        return base64.b64encode(ct).decode("utf-8")

    def decrypt_with_my_key(self, payload_b64: str) -> str:
        ch = self._make_crypto()
        ct = base64.b64decode(payload_b64)
        return ch.decrypt(ct)

    # ---------------- SEND ----------------
    def send_chat_message(self):
        msg = self.msg_entry.get().strip() if self.msg_entry else ""
        if not msg:
            return
        if not self.current_user or not self.chat_partner:
            messagebox.showerror("Hata", "Chat alicisi secili degil.")
            return

        try:
            payload_b64 = self.encrypt_with_my_key(msg)

            with self.socket_lock:
                self.socket.send_message(self.current_user, self.chat_partner, payload_b64)
                resp = self.socket.receive_json()

            if not resp or resp.get("status") != "ok":
                messagebox.showerror("Hata", f"Mesaj gonderilemedi: {resp}")
                return

            self.add_message_bubble("Ben", msg, partner_key=self.chat_partner, save_history=True, render_now=True)
            self.msg_entry.delete(0, "end")

        except Exception as e:
            messagebox.showerror("Hata", f"Mesaj gonderilemedi: {e}")

    # ---------------- LOGOUT ----------------
    def logout(self):
        self.stop_polling()
        try:
            if self.current_user:
                with self.socket_lock:
                    self.socket.send_logout(self.current_user)
                    _ = self.socket.receive_json()
        except Exception:
            pass
        finally:
            self.current_user = None
            self.current_password = None
            self.chat_partner = None
            self.chat_area = None
            self.build_login_screen()

    # ---------------- LOCAL DELETE (does not affect other user) ----------------
    def clear_chat(self):
        """
        Local-only clear:
        - clears local UI/history for this device
        - sets hidden_before_id[partner] so old server messages won't reappear
        - does NOT delete anything on server
        """
        if not self.chat_partner:
            return
        if not messagebox.askyesno("Onay", "Bu cihazdaki sohbet gecmisini silmek istiyor musun?"):
            return

        partner = self.chat_partner

        # set hide threshold to the max seen id for this partner (so old messages won't come back)
        seen_set = self.seen_message_ids_by_partner.get(partner, set())
        max_seen = 0
        for x in seen_set:
            try:
                xi = int(x)
                if xi > max_seen:
                    max_seen = xi
            except Exception:
                pass
        # if we have never seen any id, keep existing value
        if max_seen > 0:
            self.hidden_before_id[partner] = max_seen
            self.save_local_state()

        # clear local history + unread
        self.chat_history[partner] = []
        self.unread_counts[partner] = 0

        if self.chat_area:
            for w in self.chat_area.winfo_children():
                w.destroy()


if __name__ == "__main__":
    app = ClientApp()
    app.mainloop()
