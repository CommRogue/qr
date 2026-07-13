"""Round-trip check: encode a file to QR images, decode them back. Run: uv run test_roundtrip.py"""

import os
import tempfile
from pathlib import Path

from typer.testing import CliRunner

from qr_tool.cli import app

runner = CliRunner()


def test_roundtrip() -> None:
    # Incompressible, so it survives _maybe_compress and really spans several chunks.
    original = os.urandom(5000)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src = tmp / "payload.bin"
        src.write_bytes(original)

        res = runner.invoke(
            app, ["encode", str(src), "--output-dir", str(tmp / "qr"), "--no-display"]
        )
        assert res.exit_code == 0, res.output
        assert len(list((tmp / "qr").glob("*.png"))) > 1, "expected a multi-chunk split"

        out = tmp / "decoded.bin"
        # Pass the directory, exercising the folder-expansion path too.
        res = runner.invoke(app, ["decode", str(tmp / "qr"), "--output", str(out)])
        assert res.exit_code == 0, res.output
        assert out.read_bytes() == original, "round-trip corrupted the payload"


if __name__ == "__main__":
    test_roundtrip()
    print("roundtrip ok")
