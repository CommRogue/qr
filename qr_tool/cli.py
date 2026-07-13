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


def _read_qr(path: Path) -> bytes:
    """Read the QR payload from an image, retrying with cleanups for photos."""
    import cv2
    from pyzbar.pyzbar import ZBarSymbol, decode as zbar_decode

    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise typer.BadParameter(f"Could not read {path}")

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
        found = zbar_decode(prep(img), symbols=[ZBarSymbol.QRCODE])
        if found:
            return found[0].data

    raise typer.BadParameter(f"No QR code found in {path}")


def _display_qr_codes(paths: list[Path]) -> None:
    """Simple Tkinter viewer to browse QR code images."""
    import tkinter as tk
    from PIL import Image, ImageTk

    root = tk.Tk()
    root.title("QR Codes")
    root.configure(background="white")

    label = tk.Label(root, bg="white")
    label.pack(padx=20, pady=20)
    info = tk.Label(root, bg="white")
    info.pack(pady=10)

    idx = 0
    photo: ImageTk.PhotoImage | None = None

    def show() -> None:
        nonlocal photo
        img = Image.open(paths[idx]).resize((800, 800))
        photo = ImageTk.PhotoImage(img)
        label.config(image=photo)
        info.config(
            text=f"{idx + 1}/{len(paths)} - Enter/→ next, ← previous, Esc to quit"
        )

    def on_key(event: tk.Event) -> None:
        nonlocal idx
        if event.keysym in ("Return", "Right") and idx + 1 < len(paths):
            idx += 1
            show()
        elif event.keysym == "Left" and idx > 0:
            idx -= 1
            show()
        elif event.keysym in ("Escape", "q"):
            root.destroy()

    root.bind("<Key>", on_key)
    show()
    root.mainloop()


@app.command()
def encode(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    output_dir: Path = typer.Option(Path("qr_output"), help="Directory to write QR images."),
    display: bool = typer.Option(True, help="Display each QR code for scanning."),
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
        typer.echo("Opening QR code viewer. Use Enter/→ for next, ← for previous.")
        _display_qr_codes(paths)


@app.command()
def decode(
    images: List[Path] = typer.Argument(
        ..., exists=True, readable=True, dir_okay=True
    ),
    output: Path | None = typer.Option(None, help="Output file path."),
) -> None:
    """Decode QR code images back into the original file."""
    chunks: dict[int, bytes] = {}
    total_expected: int | None = None

    # Gather all image paths, expanding directories.
    image_paths: List[Path] = []
    exts = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff"}
    for p in images:
        if p.is_dir():
            image_paths.extend(
                sorted(q for q in p.iterdir() if q.suffix.lower() in exts)
            )
        else:
            image_paths.append(p)

    if not image_paths:
        raise typer.BadParameter("No image files provided")

    for path in sorted(image_paths):
        raw = base64.b64decode(_read_qr(path))
        idx, total = struct.unpack(">HH", raw[:4])
        chunk = raw[4:]
        chunks[idx] = chunk
        total_expected = total_expected or total
        if total_expected != total:
            raise typer.BadParameter("Mismatched total chunks in QR codes")

    if total_expected is None or len(chunks) != total_expected:
        raise typer.BadParameter("Missing QR chunks; expected complete sequence")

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
