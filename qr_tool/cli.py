import base64
import math
import struct
import zlib
from pathlib import Path
from typing import List

import segno
import typer

app = typer.Typer(help="Encode and decode files to/from QR codes.")

# Maximum payload per QR code chunk (bytes), before base64 expands it ~4/3.
# Kept well under version-40 capacity: at level M this lands around version 32,
# which a phone can still read off a screen. Raising it trades scannability for
# fewer images, and 2200 at level L was already too dense to photograph.
CHUNK_SIZE = 1200
ERROR_LEVEL = "m"


def _maybe_compress(data: bytes) -> tuple[bytes, bool]:
    """Compress data with zlib if it results in a smaller payload."""
    compressed = zlib.compress(data)
    if len(compressed) < len(data):
        return compressed, True
    return data, False


def _decode_qr(gray) -> bytes | None:
    """Read a QR payload from a grayscale array, retrying cleanups for photos."""
    import cv2
    from pyzbar.pyzbar import ZBarSymbol, decode as zbar_decode

    # Screen photos carry moire and uneven lighting that zbar won't read raw;
    # Otsu flattens both. Downscaling rescues shots where the modules smear.
    attempts = (
        lambda g: g,
        lambda g: cv2.threshold(
            cv2.GaussianBlur(g, (5, 5), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )[1],
        lambda g: cv2.resize(g, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA),
    )
    for prep in attempts:
        found = zbar_decode(prep(gray), symbols=[ZBarSymbol.QRCODE])
        if found:
            return found[0].data
    return None


def _read_qr(path: Path) -> bytes:
    """Read the QR payload from a single image file."""
    import cv2

    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise typer.BadParameter(f"Could not read {path}")
    data = _decode_qr(img)
    if data is None:
        raise typer.BadParameter(f"No QR code found in {path}")
    return data


def _iter_video_qr(path: Path, frame_step: int):
    """Yield QR payloads from a video, one per frame that decodes."""
    import cv2

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise typer.BadParameter(f"Could not open video {path}")
    try:
        i = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if i % frame_step == 0:
                data = _decode_qr(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
                if data is not None:
                    yield data
            i += 1
    finally:
        cap.release()


def _stream_qr_codes(paths: list[Path], fps: float) -> None:
    """Tkinter viewer that auto-cycles the QR codes in a loop, for filming."""
    import tkinter as tk
    from PIL import Image, ImageTk

    root = tk.Tk()
    root.title("QR stream")
    root.configure(background="white")

    label = tk.Label(root, bg="white")
    label.pack(padx=20, pady=20)
    info = tk.Label(root, bg="white")
    info.pack(pady=10)

    delay = max(1, round(1000 / fps))
    state = {"idx": 0, "paused": False, "photo": None}

    def show() -> None:
        i = state["idx"]
        img = Image.open(paths[i]).resize((800, 800))
        state["photo"] = ImageTk.PhotoImage(img)  # keep a ref or Tk drops it
        label.config(image=state["photo"])
        status = "paused" if state["paused"] else f"{fps:g} fps"
        info.config(
            text=f"{i + 1}/{len(paths)}  ({status})  Space=pause  ←/→ step  Esc=quit"
        )

    def tick() -> None:
        if not state["paused"]:
            state["idx"] = (state["idx"] + 1) % len(paths)
            show()
        root.after(delay, tick)

    def step(delta: int) -> None:
        state["idx"] = (state["idx"] + delta) % len(paths)
        show()

    def on_key(event: tk.Event) -> None:
        if event.keysym == "space":
            state["paused"] = not state["paused"]
            show()
        elif event.keysym == "Right" and state["paused"]:
            step(1)
        elif event.keysym == "Left" and state["paused"]:
            step(-1)
        elif event.keysym in ("Escape", "q"):
            root.destroy()

    root.bind("<Key>", on_key)
    show()
    root.after(delay, tick)
    root.mainloop()


@app.command()
def encode(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    output_dir: Path = typer.Option(Path("qr_output"), help="Directory to write QR images."),
    display: bool = typer.Option(True, help="Show the streaming viewer to film."),
    fps: float = typer.Option(
        8.0, help="QR codes shown per second in the viewer. Lower if frames blur."
    ),
) -> None:
    """Encode FILE into a sequence of QR codes."""
    data = file.read_bytes()
    payload, compressed = _maybe_compress(data)

    name_bytes = file.name.encode("utf-8")
    meta = len(name_bytes).to_bytes(2, "big") + name_bytes + (b"\x01" if compressed else b"\x00")
    payload = meta + payload

    total_chunks = math.ceil(len(payload) / CHUNK_SIZE)
    output_dir.mkdir(parents=True, exist_ok=True)
    typer.echo(f"Encoding {len(data)} bytes into {total_chunks} QR codes...")

    paths: list[Path] = []
    for idx in range(total_chunks):
        chunk = payload[idx * CHUNK_SIZE : (idx + 1) * CHUNK_SIZE]
        header = struct.pack(">HH", idx, total_chunks)
        b64 = base64.b64encode(header + chunk).decode("ascii")
        img_path = output_dir / f"{file.stem}_{idx:04d}.png"
        segno.make(b64, error=ERROR_LEVEL).save(img_path, scale=10, border=4)
        typer.echo(f"Saved {img_path}")
        paths.append(img_path)

    if display and paths:
        typer.echo(f"Streaming {len(paths)} QR codes at {fps:g} fps. Film the window; Esc to quit.")
        _stream_qr_codes(paths, fps)


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}


@app.command()
def decode(
    inputs: List[Path] = typer.Argument(
        ..., exists=True, readable=True, dir_okay=True,
        help="QR images, a folder of them, or a video filming the stream.",
    ),
    output: Path | None = typer.Option(None, help="Output file path."),
    frame_step: int = typer.Option(
        1, min=1, help="Decode every Nth video frame. Raise it to speed up long videos."
    ),
) -> None:
    """Decode QR code images or a video back into the original file."""
    chunks: dict[int, bytes] = {}
    total_expected: int | None = None

    def ingest(payload: bytes) -> bool:
        """Store one QR payload; return True once every chunk is present."""
        nonlocal total_expected
        raw = base64.b64decode(payload)
        idx, total = struct.unpack(">HH", raw[:4])
        if total_expected is None:
            total_expected = total
        elif total_expected != total:
            raise typer.BadParameter("Mismatched total chunks in QR codes")
        chunks[idx] = raw[4:]
        return len(chunks) == total_expected

    # Expand directories; keep videos and images distinguishable by extension.
    paths: List[Path] = []
    for p in inputs:
        if p.is_dir():
            paths.extend(
                sorted(
                    q for q in p.iterdir()
                    if q.suffix.lower() in IMAGE_EXTS | VIDEO_EXTS
                )
            )
        else:
            paths.append(p)
    if not paths:
        raise typer.BadParameter("No image or video files provided")

    for path in paths:
        if path.suffix.lower() in VIDEO_EXTS:
            done = any(ingest(payload) for payload in _iter_video_qr(path, frame_step))
        else:
            done = ingest(_read_qr(path))
        if done:
            break  # got the full set; skip any remaining inputs/frames

    if total_expected is None:
        raise typer.BadParameter("No QR codes found in the inputs")
    if len(chunks) != total_expected:
        missing = sorted(set(range(total_expected)) - chunks.keys())
        raise typer.BadParameter(
            f"Incomplete: {len(chunks)}/{total_expected} chunks; missing {missing}. "
            "Re-film or add more images."
        )

    payload = b"".join(chunks[i] for i in range(total_expected))
    name_len = int.from_bytes(payload[:2], "big")
    name_end = 2 + name_len
    name = payload[2:name_end].decode("utf-8")
    compressed_flag = payload[name_end]
    file_data = payload[name_end + 1 :]
    if compressed_flag:
        file_data = zlib.decompress(file_data)

    out_path = output or Path(name)
    out_path.write_bytes(file_data)
    typer.echo(f"Wrote {out_path} ({len(file_data)} bytes)")


if __name__ == "__main__":
    app()
