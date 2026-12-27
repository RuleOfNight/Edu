"""Generate private local fixtures. Only the public/ folder may be mounted into Core."""
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives import serialization as fmt
from cryptography.hazmat.primitives.asymmetric import rsa


def prepare(path, industry):
    public = path / "public"
    public.mkdir(parents=True, exist_ok=True)
    private = path / "private.pem"
    if not private.exists():
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with private.open("xb") as out:
            out.write(key.private_bytes(fmt.Encoding.PEM, fmt.PrivateFormat.PKCS8, fmt.NoEncryption()))
        private.chmod(0o600)
    key = fmt.load_pem_private_key(private.read_bytes(), password=None)
    (public / "public.pem").write_bytes(key.public_key().public_bytes(
        fmt.Encoding.PEM, fmt.PublicFormat.SubjectPublicKeyInfo))
    shutil.copyfile(Path(__file__).with_name(industry + ".json"), public / "config.json")
    with closing(sqlite3.connect(public / "sample.sqlite")) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
            conn.executescript("""
            BEGIN;
            CREATE TABLE sales(tenant_id TEXT,branch_id TEXT,team TEXT,amount INTEGER,paid_at TEXT);
            INSERT INTO sales VALUES ('retail-a','HN','A',18000000,date('now')),
                ('retail-a','HN','B',2000000,date('now')), ('retail-a','HP','B',12000000,date('now')),
                ('retail-a','DN','A',9000000,date('now')), ('other','HN','A',70000000,date('now'));
            CREATE TABLE stock(tenant_id TEXT,branch_id TEXT,quantity INTEGER);
            INSERT INTO stock VALUES ('retail-a','HN',85), ('retail-a','HP',56);
            CREATE TABLE documents(tenant_id TEXT,branch_id TEXT,content TEXT);
            INSERT INTO documents VALUES ('retail-a','HN','Nộp đơn nghỉ phép trước 3 ngày làm việc.'),
                ('retail-a','HP','Chính sách riêng của Hải Phòng.');
            CREATE TABLE scores(tenant_id TEXT,class_id TEXT,student_id INTEGER);
            INSERT INTO scores VALUES ('education-b','6A',1),('education-b','6A',1),
                ('education-b','6A',1),('education-b','6A',2),('education-b','6B',3);
            COMMIT;
            """)
    return json.loads((public / "config.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    for name in ("retail","education"):
        prepare(Path("data/assistant") / name, name)
