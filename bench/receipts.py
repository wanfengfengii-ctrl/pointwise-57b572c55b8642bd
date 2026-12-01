import json
from dataclasses import dataclass

from bench.geometry import BladeRun, CutLine
from proof.intake import transaction


@dataclass(frozen=True)
class CutReceipt:
    id: int
    paper: str
    parent_id: int
    kind: str  # 'whole' 原整刀 / 'local' 局部刀
    line: CutLine
    run: BladeRun
    children: tuple[int, ...]
    order_id: int | None
    view_fp: str | None = None


def _create_current_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS cut_receipts (
        id INTEGER PRIMARY KEY, paper TEXT NOT NULL REFERENCES proof_drafts(paper),
        parent_id INTEGER NOT NULL UNIQUE REFERENCES pieces(id),
        kind TEXT NOT NULL CHECK (kind IN ('whole', 'local')),
        axis TEXT NOT NULL CHECK (axis IN ('x', 'y')),
        position TEXT NOT NULL, run TEXT NOT NULL,
        order_id INTEGER UNIQUE, view_fp TEXT
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS cut_receipt_pieces (
        receipt_id INTEGER NOT NULL REFERENCES cut_receipts(id),
        piece_id INTEGER NOT NULL REFERENCES pieces(id),
        ordinal INTEGER NOT NULL,
        PRIMARY KEY (receipt_id, piece_id)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS receipt_piece_piece ON cut_receipt_pieces(piece_id)')


def _migrate_legacy_receipts(db):
    """把旧版只有整刀、固定两子片的 cut_receipts 重建为统一首执表。"""
    db.execute('PRAGMA foreign_keys=OFF')
    with transaction(db):
        db.execute('''CREATE TABLE cut_receipt_pieces (
            receipt_id INTEGER NOT NULL REFERENCES cut_receipts(id),
            piece_id INTEGER NOT NULL REFERENCES pieces(id),
            ordinal INTEGER NOT NULL,
            PRIMARY KEY (receipt_id, piece_id)
        )''')
        db.execute('CREATE INDEX receipt_piece_piece ON cut_receipt_pieces(piece_id)')
        db.execute('''CREATE TABLE cut_receipts_v2 (
            id INTEGER PRIMARY KEY, paper TEXT NOT NULL,
            parent_id INTEGER NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('whole', 'local')),
            axis TEXT NOT NULL CHECK (axis IN ('x', 'y')),
            position TEXT NOT NULL, run TEXT NOT NULL,
            order_id INTEGER UNIQUE, view_fp TEXT
        )''')
        rows = db.execute('SELECT * FROM cut_receipts ORDER BY id').fetchall()
        for row in rows:
            db.execute('''INSERT INTO cut_receipts_v2
                (id, paper, parent_id, kind, axis, position, run, order_id, view_fp)
                VALUES (?, ?, ?, 'whole', ?, ?, ?, ?, NULL)''',
                (row['id'], row['paper'], row['parent_id'], row['axis'],
                 row['position'], row['run'], row['order_id']))
            db.execute('''INSERT INTO cut_receipt_pieces (receipt_id, piece_id, ordinal)
                VALUES (?, ?, 0), (?, ?, 1)''',
                (row['id'], row['first_child'], row['id'], row['second_child']))
            db.execute("UPDATE pieces SET birth_receipt_id = ? WHERE id IN (?, ?)",
                       (row['id'], row['first_child'], row['second_child']))
        db.execute('DROP TABLE cut_receipts')
        db.execute('ALTER TABLE cut_receipts_v2 RENAME TO cut_receipts')


def init_receipts(db):
    columns = {row['name'] for row in db.execute('PRAGMA table_info(cut_receipts)')}
    if not columns:
        _create_current_schema(db)
        return
    if 'first_child' in columns:
        _migrate_legacy_receipts(db)
    db.execute('''CREATE TABLE IF NOT EXISTS cut_receipt_pieces (
        receipt_id INTEGER NOT NULL REFERENCES cut_receipts(id),
        piece_id INTEGER NOT NULL REFERENCES pieces(id),
        ordinal INTEGER NOT NULL,
        PRIMARY KEY (receipt_id, piece_id)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS receipt_piece_piece ON cut_receipt_pieces(piece_id)')
    existing = {row['name'] for row in db.execute('PRAGMA table_info(cut_receipts)')}
    if 'kind' not in existing:
        db.execute("ALTER TABLE cut_receipts ADD COLUMN kind TEXT NOT NULL DEFAULT 'whole'")
    if 'view_fp' not in existing:
        db.execute('ALTER TABLE cut_receipts ADD COLUMN view_fp TEXT')


def insert_receipt(db, *, paper: str, parent_id: int, kind: str, line: CutLine,
                   run: BladeRun, order_id: int | None = None,
                   view_fp: str | None = None) -> int:
    if not db.in_transaction:
        raise RuntimeError('实裁首执必须随落刀事务提交')
    cursor = db.execute('''INSERT INTO cut_receipts
        (paper, parent_id, kind, axis, position, run, order_id, view_fp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
        (paper, parent_id, kind, line.axis, str(line.mm),
         json.dumps([run.start, run.end]), order_id, view_fp))
    return cursor.lastrowid


def add_receipt_piece(db, receipt_id: int, piece_id: int, ordinal: int) -> None:
    db.execute('''INSERT INTO cut_receipt_pieces (receipt_id, piece_id, ordinal)
        VALUES (?, ?, ?)''', (receipt_id, piece_id, ordinal))


def bind_birth_receipt(db, receipt_id: int, piece_ids: tuple[int, ...]) -> None:
    db.executemany('UPDATE pieces SET birth_receipt_id = ? WHERE id = ?',
                   [(receipt_id, piece_id) for piece_id in piece_ids])


def _child_ids(db, receipt_id: int) -> tuple[int, ...]:
    rows = db.execute('''SELECT piece_id FROM cut_receipt_pieces
        WHERE receipt_id = ? ORDER BY ordinal, piece_id''', (receipt_id,)).fetchall()
    if rows:
        return tuple(row['piece_id'] for row in rows)
    rows = db.execute('SELECT id FROM pieces WHERE birth_receipt_id = ? ORDER BY id',
                      (receipt_id,)).fetchall()
    return tuple(row['id'] for row in rows)


def decode_receipt(db, row) -> CutReceipt:
    start, end = json.loads(row['run'])
    kind = row['kind'] if 'kind' in row.keys() else 'whole'
    view_fp = row['view_fp'] if 'view_fp' in row.keys() else None
    return CutReceipt(row['id'], row['paper'], row['parent_id'], kind,
                      CutLine(row['axis'], int(row['position'])),
                      BladeRun(tuple(start), tuple(end)),
                      _child_ids(db, row['id']), row['order_id'], view_fp)


def read_receipt(db, cut_id: int) -> CutReceipt:
    row = db.execute('SELECT * FROM cut_receipts WHERE id = ?', (cut_id,)).fetchone()
    if row is None:
        raise KeyError('未知实裁首执')
    return decode_receipt(db, row)


def find_order_receipt(db, order_id: int) -> CutReceipt | None:
    row = db.execute('SELECT * FROM cut_receipts WHERE order_id = ?', (order_id,)).fetchone()
    return decode_receipt(db, row) if row is not None else None


def find_parent_receipt(db, parent_id: int) -> CutReceipt | None:
    row = db.execute('SELECT * FROM cut_receipts WHERE parent_id = ?', (parent_id,)).fetchone()
    return decode_receipt(db, row) if row is not None else None
