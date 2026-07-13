"""Round-trip checks for the QR CLI. Run: uv run test_roundtrip.py"""

import os
import tempfile
from pathlib import Path

import cv2
from typer.testing import CliRunner

from qr_tool.cli import app

runner = CliRunner()


def _encode(tmp: Path, original: bytes) -> Path:
    src = tmp / "payload.bin"
    src.write_bytes(original)
    res = runner.invoke(
        app, ["encode", str(src), "--output-dir", str(tmp / "qr"), "--no-display"]
    )
    assert res.exit_code == 0, res.output
    qr_dir = tmp / "qr"
    assert len(list(qr_dir.glob("*.png"))) > 1, "expected a multi-chunk split"
    return qr_dir


def _make_video(qr_dir: Path, out: Path, hold: int = 4) -> None:
    """Build a video that cycles the QR PNGs, each held for `hold` frames."""
    pngs = sorted(qr_dir.glob("*.png"))
    size = 900
    writer = cv2.VideoWriter(str(out), cv2.VideoWriter_fourcc(*"mp4v"), 30, (size, size))
    assert writer.isOpened(), "could not open VideoWriter"
    for png in pngs:
        qr = cv2.resize(cv2.imread(str(png)), (size, size), interpolation=cv2.INTER_NEAREST)
        for _ in range(hold):
            writer.write(qr)
    writer.release()


def test_images_roundtrip() -> None:
    # Incompressible, so it survives _maybe_compress and really spans several chunks.
    original = os.urandom(5000)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        qr_dir = _encode(tmp, original)
        out = tmp / "decoded.bin"
        # Pass the directory, exercising the folder-expansion path too.
        res = runner.invoke(app, ["decode", str(qr_dir), "--output", str(out)])
        assert res.exit_code == 0, res.output
        assert out.read_bytes() == original, "image round-trip corrupted the payload"


def test_video_roundtrip() -> None:
    original = os.urandom(5000)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        qr_dir = _encode(tmp, original)
        video = tmp / "stream.mp4"
        _make_video(qr_dir, video)
        out = tmp / "decoded.bin"
        res = runner.invoke(app, ["decode", str(video), "--output", str(out)])
        assert res.exit_code == 0, res.output
        assert out.read_bytes() == original, "video round-trip corrupted the payload"


if __name__ == "__main__":
    test_images_roundtrip()
    test_video_roundtrip()
    print("roundtrip ok")
