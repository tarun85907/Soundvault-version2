import os
import sys
import time
import joblib
import numpy as np
import sounddevice as sd
from python_speech_features import mfcc
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report

SAMPLE_RATE = 16000
WINDOW_SECONDS = 0.35
WINDOW_SAMPLES = int(SAMPLE_RATE * WINDOW_SECONDS)
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "audio_samples")
MODEL_DIR = os.path.join(BASE_DIR, "trained_weights")
MODEL_PATH = os.path.join(MODEL_DIR, "soundvault_mlp.pkl")

CLASSES = ["Clap", "Snap", "Noise"]


def ensure_dirs():
    os.makedirs(MODEL_DIR, exist_ok=True)
    for label in CLASSES:
        os.makedirs(os.path.join(DATA_DIR, label), exist_ok=True)


def extract_features(audio_clip: np.ndarray) -> np.ndarray:
    """
    Extracts genuine MFCC + spectral features from a 0.35s audio window.
    Snaps have higher spectral centroids and distinct MFCC envelopes compared to Claps.
    """
    audio_clip = audio_clip.astype(np.float32)
    max_val = np.max(np.abs(audio_clip))
    if max_val > 0:
        audio_clip = audio_clip / max_val  # Normalize amplitude so distance from mic doesn't fool it

    # 1. Extract 20 MFCC coefficients across time frames
    mfcc_feat = mfcc(audio_clip, samplerate=SAMPLE_RATE, numcep=20, nfilt=26, nfft=512)
    mfcc_mean = np.mean(mfcc_feat, axis=0)
    mfcc_std = np.std(mfcc_feat, axis=0)

    # 2. Zero-Crossing Rate (Snaps oscillate faster than deep Claps)
    zcr = np.mean(np.abs(np.diff(np.sign(audio_clip)))) / 2.0

    # 3. Spectral Centroid (Center of mass of frequencies)
    spectrum = np.abs(np.fft.rfft(audio_clip))
    freqs = np.fft.rfftfreq(len(audio_clip), d=1.0 / SAMPLE_RATE)
    spec_centroid = np.sum(freqs * spectrum) / (np.sum(spectrum) + 1e-8)

    return np.hstack([mfcc_mean, mfcc_std, [zcr, spec_centroid / 8000.0]])


def capture_single_transient(threshold: float = 0.08, timeout: float = 15.0):
    """
    Listens to the microphone until a sharp acoustic transient (Clap/Snap) exceeds threshold.
    Returns the captured 0.35s numpy audio array, or None on timeout.
    """
    chunk_size = int(SAMPLE_RATE * 0.05)  # 50ms chunks
    ring_buffer = np.zeros(int(SAMPLE_RATE * 0.10), dtype=np.float32)  # 100ms pre-trigger buffer
    start_time = time.time()

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=chunk_size) as stream:
        while (time.time() - start_time) < timeout:
            chunk, _ = stream.read(chunk_size)
            chunk = chunk.flatten()
            peak = np.max(np.abs(chunk))

            if peak >= threshold:
                # Grab remaining 0.25s right after the spike
                remaining_samples = WINDOW_SAMPLES - len(ring_buffer)
                post_audio, _ = stream.read(remaining_samples)
                full_clip = np.concatenate([ring_buffer, post_audio.flatten()])
                return full_clip[:WINDOW_SAMPLES]

            ring_buffer = np.concatenate([ring_buffer, chunk])[-len(ring_buffer):]

    return None


def record_training_samples(label: str, count: int = 25):
    """
    Interactive terminal recorder to build your personal Clap, Snap, and Noise dataset.
    """
    ensure_dirs()
    save_folder = os.path.join(DATA_DIR, label)
    existing = len([f for f in os.listdir(save_folder) if f.endswith(".npy")])
    print(f"\n--- Recording {count} samples for '{label}' ---")

    for i in range(count):
        if label == "Noise":
            print(f"[{i+1}/{count}] Recording ambient room noise/talking (0.35s)...")
            clip = sd.rec(WINDOW_SAMPLES, samplerate=SAMPLE_RATE, channels=1, dtype="float32")
            sd.wait()
            clip = clip.flatten()
            time.sleep(0.25)
        else:
            print(f"[{i+1}/{count}] Make a clear {label.upper()} now...")
            clip = capture_single_transient(threshold=0.08, timeout=30.0)
            if clip is None:
                print("Timed out waiting for sound. Retrying...")
                continue
            time.sleep(0.35)  # Brief cooldown so echo doesn't double-trigger

        file_path = os.path.join(save_folder, f"{label.lower()}_{existing + i + 1}.npy")
        np.save(file_path, clip)
        print(f"   Saved -> {os.path.basename(file_path)}")


def train_neural_network():
    """
    Trains the Multi-Layer Perceptron Neural Network on extracted MFCC features.
    """
    ensure_dirs()
    X, y = [], []

    for idx, label in enumerate(CLASSES):
        folder = os.path.join(DATA_DIR, label)
        files = [f for f in os.listdir(folder) if f.endswith(".npy")]
        print(f"Loaded {len(files)} samples for class '{label}'")
        for f in files:
            clip = np.load(os.path.join(folder, f))
            X.append(extract_features(clip))
            y.append(idx)

    if len(X) < 30:
        raise ValueError("Please record at least 15-25 samples per class before training!")

    X = np.array(X)
    y = np.array(y)

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42, stratify=y)

    # Neural Network: 2 hidden layers (128 -> 64 neurons) with feature scaling
    model = make_pipeline(
        StandardScaler(),
        MLPClassifier(
            hidden_layer_sizes=(128, 64),
            activation="relu",
            solver="adam",
            max_iter=600,
            random_state=42
        )
    )

    model.fit(X_train, y_train)
    preds = model.predict(X_test)
    print("\n=== Soundvault v2.0.0 Neural Network Evaluation ===")
    print(classification_report(y_test, preds, target_names=CLASSES))

    joblib.dump(model, MODEL_PATH)
    print(f"Model saved successfully to: {MODEL_PATH}")


class AcousticClassifier:
    """
    Real-time inference class used by Soundvault v2.0.0 UI.
    """
    def __init__(self):
        if not os.path.exists(MODEL_PATH):
            raise FileNotFoundError("Trained model not found! Run neural_engine.py to record & train first.")
        self.model = joblib.load(MODEL_PATH)

    def predict_clip(self, audio_clip: np.ndarray, confidence_threshold: float = 0.82):
        features = extract_features(audio_clip).reshape(1, -1)
        probs = self.model.predict_proba(features)[0]
        best_idx = int(np.argmax(probs))
        best_label = CLASSES[best_idx]
        confidence = float(probs[best_idx])

        if confidence < confidence_threshold:
            return "Uncertain", confidence
        return best_label, confidence


if __name__ == "__main__":
    print("=== Soundvault v2.0.0 Acoustic Neural Engine Trainer ===")
    print("1. Record Clap samples (25 recommended)")
    print("2. Record Snap samples (25 recommended)")
    print("3. Record Background Noise samples (25 recommended)")
    print("4. Train MFCC Neural Network")
    print("5. Live Test (Clap vs. Snap detector)")

    choice = input("\nSelect option (1-5): ").strip()
    if choice == "1":
        record_training_samples("Clap", 25)
    elif choice == "2":
        record_training_samples("Snap", 25)
    elif choice == "3":
        record_training_samples("Noise", 25)
    elif choice == "4":
        train_neural_network()
    elif choice == "5":
        clf = AcousticClassifier()
        print("\nListening live! Perform Claps or Snaps (Ctrl+C to stop)...")
        while True:
            clip = capture_single_transient(threshold=0.08, timeout=60.0)
            if clip is not None:
                label, conf = clf.predict_clip(clip)
                print(f"Detected: {label} ({conf * 100:.1f}% confidence)")
                time.sleep(0.3)
