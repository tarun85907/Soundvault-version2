import os
import json
import uuid
import shutil
import base64
import secrets
import hashlib
import tempfile
import subprocess
from datetime import datetime
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

APP_DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SoundVault_v2")
BLOBS_DIR = os.path.join(APP_DATA_DIR, "vault_blobs")
CONFIG_PATH = os.path.join(APP_DATA_DIR, "vault_config.json")
MANIFEST_PATH = os.path.join(APP_DATA_DIR, "vault_manifest.enc")


def _derive_fernet_key(secret_str: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=200_000,
    )
    return base64.urlsafe_b64encode(kdf.derive(secret_str.encode("utf-8")))


def _hash_secret(secret_str: str, salt: bytes) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", secret_str.encode("utf-8"), salt, 200_000)
    return base64.b64encode(dk).decode("utf-8")


class CipherVaultManager:
    def __init__(self):
        os.makedirs(BLOBS_DIR, exist_ok=True)
        self._hide_directory_windows(APP_DATA_DIR)

    @staticmethod
    def _hide_directory_windows(path: str):
        try:
            subprocess.run(["attrib", "+H", path], check=False, creationflags=subprocess.CREATE_NO_WINDOW)
        except Exception:
            pass

    def is_initialized(self) -> bool:
        return os.path.exists(CONFIG_PATH)

    def initialize_fresh_vault(self, pin: str, sound_type: str, sound_count: int) -> str:
        if len(pin.strip()) < 4:
            raise ValueError("PIN must be at least 4 digits/characters.")
        if sound_type not in ("Clap", "Snap") or sound_count < 1:
            raise ValueError("Choose Clap or Snap with count >= 1.")

        master_key = Fernet.generate_key()

        part1 = secrets.randbelow(9000) + 1000
        part2 = secrets.randbelow(9000) + 1000
        part3 = secrets.randbelow(9000) + 1000
        recovery_code = f"SVLT-{part1}-{part2}-{part3}"

        pin_salt = os.urandom(16)
        rec_salt = os.urandom(16)

        pin_wrapper = Fernet(_derive_fernet_key(pin.strip(), pin_salt))
        rec_wrapper = Fernet(_derive_fernet_key(recovery_code, rec_salt))

        config = {
            "pin_salt": base64.b64encode(pin_salt).decode("utf-8"),
            "pin_hash": _hash_secret(pin.strip(), pin_salt),
            "rec_salt": base64.b64encode(rec_salt).decode("utf-8"),
            "rec_hash": _hash_secret(recovery_code, rec_salt),
            "wrapped_key_pin": pin_wrapper.encrypt(master_key).decode("utf-8"),
            "wrapped_key_rec": rec_wrapper.encrypt(master_key).decode("utf-8"),
            "sound_type": sound_type,
            "sound_count": int(sound_count),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)

        self._save_manifest([], master_key)
        return recovery_code

    def _load_config(self) -> dict:
        if not self.is_initialized():
            raise RuntimeError("Vault is not initialized yet.")
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)

    def verify_pin(self, pin: str) -> bool:
        cfg = self._load_config()
        salt = base64.b64decode(cfg["pin_salt"])
        return secrets.compare_digest(_hash_secret(pin.strip(), salt), cfg["pin_hash"])

    def verify_recovery_code(self, code: str) -> bool:
        cfg = self._load_config()
        salt = base64.b64decode(cfg["rec_salt"])
        return secrets.compare_digest(_hash_secret(code.strip().upper(), salt), cfg["rec_hash"])

    def get_sound_requirement(self) -> tuple[str, int]:
        cfg = self._load_config()
        return cfg["sound_type"], int(cfg["sound_count"])

    def _unwrap_master_key_with_pin(self, pin: str) -> bytes:
        if not self.verify_pin(pin):
            raise PermissionError("Incorrect PIN.")
        cfg = self._load_config()
        salt = base64.b64decode(cfg["pin_salt"])
        wrapper = Fernet(_derive_fernet_key(pin.strip(), salt))
        return wrapper.decrypt(cfg["wrapped_key_pin"].encode("utf-8"))

    def _unwrap_master_key_with_recovery(self, code: str) -> bytes:
        if not self.verify_recovery_code(code):
            raise PermissionError("Invalid Recovery Code.")
        cfg = self._load_config()
        salt = base64.b64decode(cfg["rec_salt"])
        wrapper = Fernet(_derive_fernet_key(code.strip().upper(), salt))
        return wrapper.decrypt(cfg["wrapped_key_rec"].encode("utf-8"))

    def _load_manifest(self, master_key: bytes) -> list[dict]:
        if not os.path.exists(MANIFEST_PATH):
            return []
        fernet = Fernet(master_key)
        with open(MANIFEST_PATH, "rb") as f:
            encrypted_data = f.read()
        decrypted = fernet.decrypt(encrypted_data).decode("utf-8")
        return json.loads(decrypted)

    def _save_manifest(self, entries: list[dict], master_key: bytes):
        fernet = Fernet(master_key)
        raw = json.dumps(entries, indent=2).encode("utf-8")
        with open(MANIFEST_PATH, "wb") as f:
            f.write(fernet.encrypt(raw))

    def list_locked_files(self, pin: str) -> list[dict]:
        master_key = self._unwrap_master_key_with_pin(pin)
        return self._load_manifest(master_key)

    def lock_file_into_vault(self, source_path: str, pin: str) -> dict:
        if not os.path.isfile(source_path):
            raise FileNotFoundError("Selected file does not exist.")

        master_key = self._unwrap_master_key_with_pin(pin)
        fernet = Fernet(master_key)

        file_id = uuid.uuid4().hex
        blob_path = os.path.join(BLOBS_DIR, f"{file_id}.svlt")
        file_size = os.path.getsize(source_path)

        with open(source_path, "rb") as src:
            plaintext = src.read()

        ciphertext = fernet.encrypt(plaintext)
        with open(blob_path, "wb") as dst:
            dst.write(ciphertext)

        os.remove(source_path)

        entry = {
            "id": file_id,
            "filename": os.path.basename(source_path),
            "original_path": os.path.abspath(source_path),
            "size_bytes": file_size,
            "locked_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }

        manifest = self._load_manifest(master_key)
        manifest.append(entry)
        self._save_manifest(manifest, master_key)
        return entry

    def open_single_file_temp(self, file_id: str, pin: str) -> str:
        master_key = self._unwrap_master_key_with_pin(pin)
        manifest = self._load_manifest(master_key)
        target = next((item for item in manifest if item["id"] == file_id), None)
        if not target:
            raise FileNotFoundError("Locked file record not found.")

        blob_path = os.path.join(BLOBS_DIR, f"{file_id}.svlt")
        fernet = Fernet(master_key)

        with open(blob_path, "rb") as f:
            decrypted_bytes = fernet.decrypt(f.read())

        temp_dir = tempfile.mkdtemp(prefix="svlt_session_")
        temp_file_path = os.path.join(temp_dir, target["filename"])
        with open(temp_file_path, "wb") as out:
            out.write(decrypted_bytes)

        return temp_file_path

    @staticmethod
    def wipe_temp_session(temp_file_path: str):
        try:
            temp_dir = os.path.dirname(temp_file_path)
            if os.path.exists(temp_file_path):
                size = os.path.getsize(temp_file_path)
                with open(temp_file_path, "wb") as f:
                    f.write(b"\x00" * size)
                os.remove(temp_file_path)
            if os.path.isdir(temp_dir) and "svlt_session_" in temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass

    def remove_lock_permanently(self, file_id: str, pin: str) -> str:
        master_key = self._unwrap_master_key_with_pin(pin)
        manifest = self._load_manifest(master_key)
        target = next((item for item in manifest if item["id"] == file_id), None)
        if not target:
            raise FileNotFoundError("Locked file record not found.")

        blob_path = os.path.join(BLOBS_DIR, f"{file_id}.svlt")
        fernet = Fernet(master_key)

        with open(blob_path, "rb") as f:
            decrypted_bytes = fernet.decrypt(f.read())

        restore_path = target["original_path"]
        os.makedirs(os.path.dirname(restore_path), exist_ok=True)
        with open(restore_path, "wb") as out:
            out.write(decrypted_bytes)

        if os.path.exists(blob_path):
            os.remove(blob_path)

        updated_manifest = [item for item in manifest if item["id"] != file_id]
        self._save_manifest(updated_manifest, master_key)
        return restore_path
    def change_pin(self, current_pin: str, new_pin: str):
        if len(new_pin.strip()) < 4:
            raise ValueError("New PIN must be at least 4 characters.")
        master_key = self._unwrap_master_key_with_pin(current_pin)
        cfg = self._load_config()

        new_salt = os.urandom(16)
        new_wrapper = Fernet(_derive_fernet_key(new_pin.strip(), new_salt))

        cfg["pin_salt"] = base64.b64encode(new_salt).decode("utf-8")
        cfg["pin_hash"] = _hash_secret(new_pin.strip(), new_salt)
        cfg["wrapped_key_pin"] = new_wrapper.encrypt(master_key).decode("utf-8")

        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)

    def change_sound_pattern(self, new_sound_type: str, new_sound_count: int):
        if new_sound_type not in ("Clap", "Snap") or new_sound_count < 1:
            raise ValueError("Invalid sound type or count.")
        cfg = self._load_config()
        cfg["sound_type"] = new_sound_type
        cfg["sound_count"] = int(new_sound_count)

        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)

    def emergency_reset_with_recovery_code(
        self, recovery_code: str, new_pin: str, new_sound_type: str, new_sound_count: int
    ) -> str:
        if len(new_pin.strip()) < 4:
            raise ValueError("New PIN must be at least 4 characters.")
        if new_sound_type not in ("Clap", "Snap") or new_sound_count < 1:
            raise ValueError("Invalid sound type or count.")

        master_key = self._unwrap_master_key_with_recovery(recovery_code)

        part1 = secrets.randbelow(9000) + 1000
        part2 = secrets.randbelow(9000) + 1000
        part3 = secrets.randbelow(9000) + 1000
        new_recovery_code = f"SVLT-{part1}-{part2}-{part3}"

        pin_salt = os.urandom(16)
        rec_salt = os.urandom(16)

        pin_wrapper = Fernet(_derive_fernet_key(new_pin.strip(), pin_salt))
        rec_wrapper = Fernet(_derive_fernet_key(new_recovery_code, rec_salt))

        cfg = self._load_config()
        cfg["pin_salt"] = base64.b64encode(pin_salt).decode("utf-8")
        cfg["pin_hash"] = _hash_secret(new_pin.strip(), pin_salt)
        cfg["rec_salt"] = base64.b64encode(rec_salt).decode("utf-8")
        cfg["rec_hash"] = _hash_secret(new_recovery_code, rec_salt)
        cfg["wrapped_key_pin"] = pin_wrapper.encrypt(master_key).decode("utf-8")
        cfg["wrapped_key_rec"] = rec_wrapper.encrypt(master_key).decode("utf-8")
        cfg["sound_type"] = new_sound_type
        cfg["sound_count"] = int(new_sound_count)

        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)

        return new_recovery_code
