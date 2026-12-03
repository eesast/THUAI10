"""Exercise minimal runtime codecs and standard libraries under competition limits."""

import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "logic/mujoco"
sys.path.insert(0, str(ROOT))

CHECK = r"""
import bz2, ctypes, dbm.gnu, dbm.ndbm, hashlib, io, json, lzma
import multiprocessing, pathlib, sqlite3, ssl, subprocess, sys, uuid, zlib
import numpy as np
import onnxruntime as ort
from PIL import Image

options = ort.SessionOptions()
options.intra_op_num_threads = options.inter_op_num_threads = 1
session = ort.InferenceSession('/model.onnx', sess_options=options, providers=['CPUExecutionProvider'])
inputs = {item.name: np.zeros([n if isinstance(n, int) else 1 for n in item.shape], dtype=np.float32)
          for item in session.get_inputs()}
outputs = session.run(None, inputs)
assert outputs and all(np.isfinite(item).all() for item in outputs)
assert sqlite3.sqlite_version == '3.54.1'
assert zlib.ZLIB_RUNTIME_VERSION == '1.4'
assert ctypes.CDLL('/usr/local/lib/libzstd.so.1').ZSTD_versionNumber() == 10600
assert ssl.OPENSSL_VERSION.startswith('OpenSSL 3.0.')
assert ssl.create_default_context().cert_store_stats()['x509_ca'] > 0
payload = b'neon-arena-runtime' * 100
for codec in (bz2, lzma, zlib):
    assert codec.decompress(codec.compress(payload)) == payload
with sqlite3.connect(':memory:') as db:
    db.execute('create virtual table search using fts5(content)')
    db.execute('insert into search values (?)', ('arena',))
    assert db.execute("select content from search where search match 'arena'").fetchone()[0] == 'arena'
for backend in (dbm.gnu, dbm.ndbm):
    with backend.open('/tmp/' + backend.__name__, 'c') as db:
        db[b'test'] = payload
        assert db[b'test'] == payload
assert uuid.UUID(str(uuid.uuid4())).version == 4
lock = multiprocessing.Lock()
with lock:
    assert hashlib.sha256(payload).hexdigest()
subprocess.run([sys.executable, '-I', '-B', '-c', 'import ssl,sqlite3,numpy'], check=True)
pixels = np.arange(16 * 16 * 3, dtype=np.uint8).reshape(16, 16, 3)
image = Image.fromarray(pixels)
formats = [('PNG', {}), ('JPEG', {}), ('TIFF', {'compression': 'zstd'})]
for name, options in formats:
    stream = io.BytesIO()
    image.save(stream, format=name, **options)
    stream.seek(0)
    restored = Image.open(stream)
    restored.load()
    assert restored.size == image.size
    if name != 'JPEG':
        assert np.array_equal(np.asarray(restored), pixels)
    if name == 'TIFF':
        assert restored.tag_v2[259] == 50000
print(json.dumps({'python': sys.version.split()[0], 'numpy': np.__version__,
    'onnxruntime': ort.__version__, 'sqlite': sqlite3.sqlite_version,
    'zlib': zlib.ZLIB_RUNTIME_VERSION, 'zstd': '1.6.0', 'openssl': ssl.OPENSSL_VERSION,
    'onnx_inference': {'model': 'Holosoma G1 29-DoF', 'output_shapes': [list(item.shape) for item in outputs]},
    'image_codecs': ['PNG', 'JPEG', 'TIFF/Zstd'],
    'standard_library': ['ssl', 'sqlite/FTS5', 'bz2', 'lzma', 'zlib', 'dbm.gnu', 'dbm.ndbm', 'uuid', 'multiprocessing', 'subprocess']}))
"""


def main():
    from embodied_arena.platform.isolation import docker, probe
    from embodied_arena.platform.security import runtime_flags
    from embodied_arena.platform.settings import Settings

    settings = Settings()
    node = probe(settings)
    if not node["ready"]:
        raise RuntimeError(node["message"])
    model = (ROOT / "third_party/holosoma/fastsac_g1_29dof.onnx").resolve(strict=True)
    name = "arena-runtime-validation-" + uuid.uuid4().hex
    try:
        result = docker(
            [
                "run",
                "--rm",
                "--name",
                name,
                "-v",
                f"{model}:/model.onnx:ro",
                *runtime_flags(settings),
                "--entrypoint",
                "python",
                node["image_id"],
                "-I",
                "-B",
                "-c",
                CHECK,
            ],
            timeout=120,
        )
    finally:
        docker(["rm", "-f", name])
    if result.returncode:
        raise RuntimeError(result.stderr)
    report = {"image_id": node["image_id"], "runtime": json.loads(result.stdout)}
    output = ROOT / "artifacts/security_fix/runtime.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
