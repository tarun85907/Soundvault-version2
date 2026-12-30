import os
import sys
import time
import threading
import customtkinter as ctk
from tkinter import filedialog, messagebox
from cipher_vault import CipherVaultManager
from neural_engine import AcousticClassifier, capture_single_transient

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class SoundVaultV2App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Soundvault v2.0.0 — Acoustic Biometric File Vault")
        self.geometry("920x580")
        self.resizable(False, False)

        self.vault = CipherVaultManager()
        try:
            self.classifier = AcousticClassifier()
        except Exception as e:
            messagebox.showerror("Neural Engine Error", f"Failed to load ML model:\n{e}")
            self.destroy()
            return

        self.active_pin = None
        self.active_temp_files = []
        self.protocol("WM_DELETE_WINDOW", self.on_app_close)

        if not self.vault.is_initialized():
            self.show_first_launch_wizard()
        else:
            self.build_main_layout()

    def on_app_close(self):
        for temp_path in self.active_temp_files:
            self.vault.wipe_temp_session(temp_path)
        self.destroy()

    def clear_root(self):
        for widget in self.winfo_children():
            widget.destroy()

    def show_first_launch_wizard(self):
        self.clear_root()
        frame = ctk.CTkFrame(self, corner_radius=14)
        frame.pack(fill="both", expand=True, padx=40, pady=30)

        ctk.CTkLabel(frame, text="Welcome to Soundvault v2.0.0", font=("Segoe UI", 24, "bold")).pack(pady=(25, 5))
        ctk.CTkLabel(
            frame,
            text="Fresh Setup: Create your Master PIN and register your Acoustic Key (Clap or Snap).",
            text_color="#94a3b8",
        ).pack(pady=(0, 20))

        form = ctk.CTkFrame(frame, fg_color="transparent")
        form.pack(pady=5)

        ctk.CTkLabel(form, text="Set Master PIN (min 4 digits):", font=("Segoe UI", 13, "bold")).grid(row=0, column=0, sticky="w", pady=8, padx=10)
        self.setup_pin_entry = ctk.CTkEntry(form, show="*", width=220, placeholder_text="Enter new PIN")
        self.setup_pin_entry.grid(row=0, column=1, pady=8, padx=10)

        ctk.CTkLabel(form, text="Choose Trigger Sound:", font=("Segoe UI", 13, "bold")).grid(row=1, column=0, sticky="w", pady=8, padx=10)
        self.setup_sound_var = ctk.StringVar(value="Clap")
        ctk.CTkSegmentedButton(form, values=["Clap", "Snap"], variable=self.setup_sound_var, width=220).grid(row=1, column=1, pady=8, padx=10)

        ctk.CTkLabel(form, text="How Many Times:", font=("Segoe UI", 13, "bold")).grid(row=2, column=0, sticky="w", pady=8, padx=10)
        self.setup_count_var = ctk.StringVar(value="2")
        ctk.CTkOptionMenu(form, values=["1", "2", "3", "4", "5"], variable=self.setup_count_var, width=220).grid(row=2, column=1, pady=8, padx=10)

        self.setup_status = ctk.CTkLabel(frame, text="Step 1: Click below to record your chosen sound pattern.", font=("Segoe UI", 13), text_color="#38bdf8")
        self.setup_status.pack(pady=(20, 10))

        self.setup_btn = ctk.CTkButton(frame, text="Record & Verify Sound Pattern", height=42, width=260, font=("Segoe UI", 14, "bold"), command=self.start_setup_recording)
        self.setup_btn.pack(pady=10)

    def start_setup_recording(self):
        pin = self.setup_pin_entry.get().strip()
        if len(pin) < 4:
            messagebox.showwarning("Invalid PIN", "Please enter a PIN with at least 4 characters.")
            return

        target_sound = self.setup_sound_var.get()
        target_count = int(self.setup_count_var.get())
        self.setup_btn.configure(state="disabled")

        def worker():
            for round_num, label_text in [(1, "Step 1/2 — Initial Recording"), (2, "Step 2/2 — Repeat Once to Confirm")]:
                detected = 0
                while detected < target_count:
                    self.after(0, lambda r=label_text, d=detected: self.setup_status.configure(
                        text=f"{r}: Perform {target_sound} ({d}/{target_count})...", text_color="#38bdf8"
                    ))
                    clip = capture_single_transient(threshold=0.08, timeout=20.0)
                    if clip is None:
                        self.after(0, lambda: self.setup_status.configure(text="Timed out. Click button to retry.", text_color="#f87171"))
                        self.after(0, lambda: self.setup_btn.configure(state="normal"))
                        return
                    pred, conf = self.classifier.predict_clip(clip)
                    if pred == target_sound:
                        detected += 1
                        time.sleep(0.3)
                    else:
                        self.after(0, lambda p=pred: self.setup_status.configure(
                            text=f"Wrong sound detected ({p})! Restarting confirmation...", text_color="#f87171"
                        ))
                        detected = 0
                        time.sleep(0.8)

            recovery_code = self.vault.initialize_fresh_vault(pin, target_sound, target_count)
            self.active_pin = pin
            self.after(0, lambda: self.show_recovery_code_once(recovery_code))

        threading.Thread(target=worker, daemon=True).start()

    def show_recovery_code_once(self, recovery_code: str):
        self.clear_root()
        frame = ctk.CTkFrame(self, corner_radius=14)
        frame.pack(fill="both", expand=True, padx=40, pady=30)

        ctk.CTkLabel(frame, text="Vault Initialized Successfully!", font=("Segoe UI", 22, "bold"), text_color="#4ade80").pack(pady=(25, 10))
        ctk.CTkLabel(
            frame,
            text="Please remember this code — in case of forgetting the PIN, the sound, or both, this will be useful:",
            font=("Segoe UI", 14, "bold"),
            text_color="#fbbf24",
            wraplength=650,
        ).pack(pady=(5, 15))

        code_box = ctk.CTkEntry(frame, width=320, height=45, font=("Consolas", 20, "bold"), justify="center")
        code_box.insert(0, recovery_code)
        code_box.configure(state="readonly")
        code_box.pack(pady=10)

        btn_row = ctk.CTkFrame(frame, fg_color="transparent")
        btn_row.pack(pady=10)

        def copy_code():
            self.clipboard_clear()
            self.clipboard_append(recovery_code)
            messagebox.showinfo("Copied", "Recovery Code copied to clipboard!")

        def save_txt():
            path = filedialog.asksaveasfilename(defaultextension=".txt", initialfile="Soundvault_Recovery_Code.txt")
            if path:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(
                        f"Soundvault v2.0.0 Recovery Code: {recovery_code}\n"
                        "Please remember this code — in case of forgetting the PIN, the sound, or both, this will be useful.\n"
                    )
                messagebox.showinfo("Saved", "Recovery Code saved safely!")

        ctk.CTkButton(btn_row, text="Copy Code", width=140, command=copy_code).pack(side="left", padx=8)
        ctk.CTkButton(btn_row, text="Save as .txt", width=140, command=save_txt).pack(side="left", padx=8)

        ctk.CTkButton(
            frame,
            text="I Have Saved My Code — Enter Soundvault ->",
            height=42,
            width=300,
            fg_color="#0284c7",
            font=("Segoe UI", 14, "bold"),
            command=self.build_main_layout,
        ).pack(pady=(25, 10))

    def build_main_layout(self):
        self.clear_root()

        sidebar = ctk.CTkFrame(self, width=210, corner_radius=0, fg_color="#0f172a")
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        ctk.CTkLabel(sidebar, text="SOUNDVAULT", font=("Segoe UI", 20, "bold"), text_color="#38bdf8").pack(pady=(25, 2))
        ctk.CTkLabel(sidebar, text="v2.0.0 • Neural Vault", font=("Segoe UI", 11), text_color="#64748b").pack(pady=(0, 25))

        ctk.CTkButton(sidebar, text="🔒  My Vault", anchor="w", height=40, fg_color="transparent", hover_color="#1e293b", command=self.show_vault_tab).pack(fill="x", padx=12, pady=4)
        ctk.CTkButton(sidebar, text="⚙️  Security Settings", anchor="w", height=40, fg_color="transparent", hover_color="#1e293b", command=self.show_settings_tab).pack(fill="x", padx=12, pady=4)
        ctk.CTkButton(sidebar, text="🆘  Recovery Reset", anchor="w", height=40, fg_color="transparent", hover_color="#1e293b", command=self.show_recovery_tab).pack(fill="x", padx=12, pady=4)

        ctk.CTkLabel(sidebar, text="● MFCC Engine: Ready", font=("Segoe UI", 11), text_color="#4ade80").pack(side="bottom", pady=20)

        self.content_area = ctk.CTkFrame(self, corner_radius=0, fg_color="#111827")
        self.content_area.pack(side="right", fill="both", expand=True)

        self.show_vault_tab()

    def clear_content(self):
        for w in self.content_area.winfo_children():
            w.destroy()
    def show_vault_tab(self):
        self.clear_content()

        header = ctk.CTkFrame(self.content_area, fg_color="transparent")
        header.pack(fill="x", padx=25, pady=(22, 10))

        ctk.CTkLabel(header, text="Protected Vault Files", font=("Segoe UI", 22, "bold")).pack(side="left")
        ctk.CTkButton(header, text="+ Lock New File", height=36, fg_color="#0284c7", font=("Segoe UI", 13, "bold"), command=self.add_file_to_vault).pack(side="right")

        if not self.active_pin:
            pin_box = ctk.CTkFrame(self.content_area, corner_radius=12)
            pin_box.pack(pady=70, padx=60, fill="x")
            ctk.CTkLabel(pin_box, text="Enter Master PIN to View Stored Vault List", font=("Segoe UI", 16, "bold")).pack(pady=(20, 10))
            entry = ctk.CTkEntry(pin_box, show="*", width=220, justify="center")
            entry.pack(pady=8)

            def unlock_list():
                p = entry.get().strip()
                if self.vault.verify_pin(p):
                    self.active_pin = p
                    self.show_vault_tab()
                else:
                    messagebox.showerror("Access Denied", "Incorrect PIN.")

            ctk.CTkButton(pin_box, text="Load My Vault", command=unlock_list).pack(pady=(8, 20))
            return

        files = self.vault.list_locked_files(self.active_pin)

        scroll = ctk.CTkScrollableFrame(self.content_area, fg_color="#1f2937", corner_radius=10)
        scroll.pack(fill="both", expand=True, padx=25, pady=(5, 25))

        if not files:
            ctk.CTkLabel(scroll, text="No files locked yet. Click '+ Lock New File' to hide & encrypt a file.", text_color="#9ca3af").pack(pady=60)
            return

        for item in files:
            row = ctk.CTkFrame(scroll, fg_color="#111827", corner_radius=8)
            row.pack(fill="x", padx=10, pady=6)

            size_kb = max(1, item["size_bytes"] // 1024)
            short_name = item["filename"] if len(item["filename"]) <= 28 else item["filename"][:25] + "..."
            info = f"📄  {short_name}  ({size_kb} KB)"

            ctk.CTkButton(
                row,
                text="Remove Lock",
                width=105,
                fg_color="#dc2626",
                hover_color="#b91c1c",
                command=lambda fid=item["id"], fname=item["filename"]: self.open_stealth_2fa_modal(fid, fname, mode="remove"),
            ).pack(side="right", padx=(5, 12), pady=8)

            ctk.CTkButton(
                row,
                text="Open File",
                width=95,
                fg_color="#0284c7",
                command=lambda fid=item["id"], fname=item["filename"]: self.open_stealth_2fa_modal(fid, fname, mode="open"),
            ).pack(side="right", padx=5, pady=8)

            ctk.CTkLabel(row, text=info, font=("Segoe UI", 13, "bold"), anchor="w").pack(side="left", padx=15, pady=12, fill="x", expand=True)
        
    def add_file_to_vault(self):
        if not self.active_pin:
            messagebox.showinfo("PIN Required", "Please unlock your vault list first.")
            return
        file_path = filedialog.askopenfilename(title="Select File to Hide & Encrypt")
        if not file_path:
            return
        try:
            entry = self.vault.lock_file_into_vault(file_path, self.active_pin)
            messagebox.showinfo("Secured", f"'{entry['filename']}' has been AES-256 encrypted and removed from your Desktop/folder.")
            self.show_vault_tab()
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def open_stealth_2fa_modal(self, file_id: str, filename: str, mode: str):
        modal = ctk.CTkToplevel(self)
        modal.title("Security Verification")
        modal.geometry("430x310")
        modal.resizable(False, False)
        modal.grab_set()

        action_title = "Open Single File" if mode == "open" else "Permanently Remove Lock"
        ctk.CTkLabel(modal, text=action_title, font=("Segoe UI", 18, "bold")).pack(pady=(20, 4))
        ctk.CTkLabel(modal, text=f"Target: {filename}", text_color="#94a3b8").pack(pady=(0, 15))

        pin_entry = ctk.CTkEntry(modal, show="*", width=230, placeholder_text="Step 1: Enter Current PIN", justify="center")
        pin_entry.pack(pady=8)

        stealth_label = ctk.CTkLabel(modal, text="Step 2: Click Verify & Perform Acoustic Key", text_color="#38bdf8", font=("Segoe UI", 13))
        stealth_label.pack(pady=12)

        verify_btn = ctk.CTkButton(modal, text="Verify PIN & Listen", width=210, height=38)
        verify_btn.pack(pady=10)

        def run_2fa():
            entered_pin = pin_entry.get().strip()
            if not self.vault.verify_pin(entered_pin):
                messagebox.showerror("Rejected", "Incorrect PIN.", parent=modal)
                return

            verify_btn.configure(state="disabled")
            expected_sound, expected_count = self.vault.get_sound_requirement()

            def audio_worker():
                matched = 0
                while matched < expected_count:
                    self.after(0, lambda: stealth_label.configure(text="Listening... (Stealth Mode Active)", text_color="#38bdf8"))
                    clip = capture_single_transient(threshold=0.08, timeout=15.0)
                    if clip is None:
                        self.after(0, lambda: stealth_label.configure(text="Timed out. Try again.", text_color="#f87171"))
                        self.after(0, lambda: verify_btn.configure(state="normal"))
                        return

                    pred, conf = self.classifier.predict_clip(clip)
                    if pred == expected_sound:
                        matched += 1
                        time.sleep(0.3)
                    elif pred in ("Clap", "Snap") and pred != expected_sound:
                        self.after(0, lambda: stealth_label.configure(text="BLOCKED: Invalid Acoustic Trigger!", text_color="#ef4444"))
                        self.after(0, lambda: verify_btn.configure(state="normal"))
                        return

                self.after(0, lambda: self.execute_verified_file_action(modal, file_id, entered_pin, mode))

            threading.Thread(target=audio_worker, daemon=True).start()

        verify_btn.configure(command=run_2fa)

    def execute_verified_file_action(self, modal, file_id: str, pin: str, mode: str):
        modal.destroy()
        try:
            if mode == "open":
                temp_path = self.vault.open_single_file_temp(file_id, pin)
                self.active_temp_files.append(temp_path)
                os.startfile(temp_path)
                messagebox.showinfo(
                    "Single File Opened",
                    "Only this selected file is temporarily open.\nClick OK after you close the file to immediately wipe the temporary copy.",
                )
                self.vault.wipe_temp_session(temp_path)
                if temp_path in self.active_temp_files:
                    self.active_temp_files.remove(temp_path)
            else:
                restored_path = self.vault.remove_lock_permanently(file_id, pin)
                messagebox.showinfo("Lock Removed", f"File permanently decrypted and restored to:\n{restored_path}")
                self.show_vault_tab()
        except Exception as e:
            messagebox.showerror("Vault Error", str(e))
    def show_settings_tab(self):
        self.clear_content()
        ctk.CTkLabel(self.content_area, text="Security Settings", font=("Segoe UI", 22, "bold")).pack(anchor="w", padx=25, pady=(22, 15))

        pin_card = ctk.CTkFrame(self.content_area, corner_radius=10)
        pin_card.pack(fill="x", padx=25, pady=8)
        ctk.CTkLabel(pin_card, text="Change Master PIN (Requires Current PIN)", font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=15, pady=(12, 6))

        row1 = ctk.CTkFrame(pin_card, fg_color="transparent")
        row1.pack(fill="x", padx=15, pady=(0, 12))
        cur_pin_e = ctk.CTkEntry(row1, show="*", width=180, placeholder_text="Current PIN")
        cur_pin_e.pack(side="left", padx=(0, 10))
        new_pin_e = ctk.CTkEntry(row1, show="*", width=180, placeholder_text="New PIN (4+ chars)")
        new_pin_e.pack(side="left", padx=(0, 10))

        def update_pin():
            try:
                self.vault.change_pin(cur_pin_e.get(), new_pin_e.get())
                self.active_pin = new_pin_e.get().strip()
                messagebox.showinfo("Updated", "Master PIN updated successfully!")
                cur_pin_e.delete(0, "end")
                new_pin_e.delete(0, "end")
            except Exception as e:
                messagebox.showerror("Error", str(e))

        ctk.CTkButton(row1, text="Update PIN", width=130, command=update_pin).pack(side="left")

        snd_card = ctk.CTkFrame(self.content_area, corner_radius=10)
        snd_card.pack(fill="x", padx=25, pady=8)
        ctk.CTkLabel(snd_card, text="Change Acoustic Pattern (Requires Current Sound First)", font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=15, pady=(12, 6))

        row2 = ctk.CTkFrame(snd_card, fg_color="transparent")
        row2.pack(fill="x", padx=15, pady=6)
        new_snd_var = ctk.StringVar(value="Clap")
        new_cnt_var = ctk.StringVar(value="2")
        ctk.CTkSegmentedButton(row2, values=["Clap", "Snap"], variable=new_snd_var, width=160).pack(side="left", padx=(0, 10))
        ctk.CTkOptionMenu(row2, values=["1", "2", "3", "4", "5"], variable=new_cnt_var, width=90).pack(side="left", padx=(0, 10))

        snd_status = ctk.CTkLabel(snd_card, text="Click below to verify your current sound first.", text_color="#94a3b8")
        snd_status.pack(anchor="w", padx=15, pady=(4, 12))

        def start_sound_change():
            cur_type, cur_cnt = self.vault.get_sound_requirement()
            nxt_type = new_snd_var.get()
            nxt_cnt = int(new_cnt_var.get())

            def worker():
                matched = 0
                while matched < cur_cnt:
                    self.after(0, lambda: snd_status.configure(text="Verify CURRENT sound pattern now...", text_color="#38bdf8"))
                    clip = capture_single_transient(threshold=0.08, timeout=15.0)
                    if clip is None:
                        self.after(0, lambda: snd_status.configure(text="Timed out.", text_color="#f87171"))
                        return
                    pred, _ = self.classifier.predict_clip(clip)
                    if pred == cur_type:
                        matched += 1
                        time.sleep(0.3)
                    elif pred in ("Clap", "Snap"):
                        self.after(0, lambda: snd_status.configure(text="Wrong current sound! Cancelled.", text_color="#ef4444"))
                        return

                for step in ("Record NEW sound", "Repeat NEW sound once to confirm"):
                    done = 0
                    while done < nxt_cnt:
                        self.after(0, lambda s=step, d=done: snd_status.configure(text=f"{s}: {nxt_type} ({d}/{nxt_cnt})...", text_color="#fbbf24"))
                        clip = capture_single_transient(threshold=0.08, timeout=15.0)
                        if clip is None:
                            return
                        pred, _ = self.classifier.predict_clip(clip)
                        if pred == nxt_type:
                            done += 1
                            time.sleep(0.3)

                self.vault.change_sound_pattern(nxt_type, nxt_cnt)
                self.after(0, lambda: snd_status.configure(text="Acoustic pattern updated successfully!", text_color="#4ade80"))

            threading.Thread(target=worker, daemon=True).start()

        ctk.CTkButton(row2, text="Verify & Update Sound", width=180, command=start_sound_change).pack(side="left")

    def show_recovery_tab(self):
        self.clear_content()
        ctk.CTkLabel(self.content_area, text="Emergency Vault Recovery", font=("Segoe UI", 22, "bold")).pack(anchor="w", padx=25, pady=(22, 5))
        ctk.CTkLabel(
            self.content_area,
            text="Forgot your PIN, your sound, or both? Enter your Recovery Code to reset credentials safely without losing any files.",
            text_color="#94a3b8",
        ).pack(anchor="w", padx=25, pady=(0, 15))

        card = ctk.CTkFrame(self.content_area, corner_radius=10)
        card.pack(fill="x", padx=25, pady=10)

        rec_entry = ctk.CTkEntry(card, width=300, placeholder_text="Enter Recovery Code (SVLT-XXXX-XXXX-XXXX)")
        rec_entry.pack(anchor="w", padx=20, pady=(20, 10))

        new_pin_entry = ctk.CTkEntry(card, show="*", width=300, placeholder_text="Set Brand-New PIN (4+ chars)")
        new_pin_entry.pack(anchor="w", padx=20, pady=8)

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(anchor="w", padx=20, pady=8)
        rec_snd_var = ctk.StringVar(value="Clap")
        rec_cnt_var = ctk.StringVar(value="2")
        ctk.CTkSegmentedButton(row, values=["Clap", "Snap"], variable=rec_snd_var, width=180).pack(side="left", padx=(0, 10))
        ctk.CTkOptionMenu(row, values=["1", "2", "3", "4", "5"], variable=rec_cnt_var, width=110).pack(side="left")

        def do_recovery():
            try:
                new_code = self.vault.emergency_reset_with_recovery_code(
                    rec_entry.get(), new_pin_entry.get(), rec_snd_var.get(), int(rec_cnt_var.get())
                )
                self.active_pin = new_pin_entry.get().strip()
                messagebox.showinfo(
                    "Recovery Complete",
                    f"PIN & Sound reset! All your files are safe.\n\nYour NEW Recovery Code is:\n{new_code}\n\nPlease save this new code!",
                )
                self.show_vault_tab()
            except Exception as e:
                messagebox.showerror("Recovery Failed", str(e))

        ctk.CTkButton(card, text="Recover Vault & Set New Credentials", width=260, height=38, fg_color="#0284c7", command=do_recovery).pack(anchor="w", padx=20, pady=(12, 20))

if __name__ == "__main__":
    app = SoundVaultV2App()
    app.mainloop()
