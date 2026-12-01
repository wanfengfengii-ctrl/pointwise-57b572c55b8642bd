import json
from dataclasses import dataclass

from bench.shape import PieceShape, shape_from_json
from proof.artwork import RectMM
from proof.intake import transaction
from proof.revisions import read_frozen_proof


@dataclass(frozen=True)
class BenchPiece:
    id: int
    paper: str
    proof_id: int
    parent_id: int | None
    bounds: RectMM
    state: str
    shape: PieceShape | None = None
    birth_receipt_id: int | None = None


def _ensure_column(db, table: str, column: str, declaration: str) -> None:
    columns = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
    if column not in columns:
        db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {declaration}')


def init_pieces(db):
    db.execute('''CREATE TABLE IF NOT EXISTS pieces (
        id INTEGER PRIMARY KEY, paper TEXT NOT NULL REFERENCES proof_drafts(paper),
        proof_id INTEGER NOT NULL REFERENCES frozen_proofs(id),
        parent_id INTEGER REFERENCES pieces(id), bounds TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('on_bench', 'split', 'picked')),
        shape TEXT, birth_receipt_id INTEGER
    )''')
    _ensure_column(db, 'pieces', 'shape', 'TEXT')
    _ensure_column(db, 'pieces', 'birth_receipt_id', 'INTEGER')
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS unique_root ON pieces (paper) WHERE parent_id IS NULL')
    db.execute('CREATE INDEX IF NOT EXISTS piece_parent ON pieces (parent_id)')


def _decode(row) -> BenchPiece:
    bounds = RectMM(*json.loads(row['bounds']))
    shape_text = row['shape'] if 'shape' in row.keys() else None
    birth_id = row['birth_receipt_id'] if 'birth_receipt_id' in row.keys() else None
    shape = shape_from_json(shape_text, bounds) if shape_text else None
    return BenchPiece(row['id'], row['paper'], row['proof_id'], row['parent_id'],
                      bounds, row['state'], shape, birth_id)


def _create_piece(db, paper, proof_id, parent_id, bounds, *,
                  shape: PieceShape | None = None,
                  birth_receipt_id: int | None = None,
                  state: str = 'on_bench') -> BenchPiece:
    shape_text = shape.to_json() if shape is not None else None
    cursor = db.execute('''INSERT INTO pieces
        (paper, proof_id, parent_id, bounds, state, shape, birth_receipt_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)''',
        (paper, proof_id, parent_id, json.dumps(bounds.as_list()), state,
         shape_text, birth_receipt_id))
    return BenchPiece(cursor.lastrowid, paper, proof_id, parent_id, bounds, state,
                      shape, birth_receipt_id)


def create_child_piece(db, parent: BenchPiece, bounds: RectMM, *,
                        shape: PieceShape, birth_receipt_id: int) -> BenchPiece:
    return _create_piece(db, parent.paper, parent.proof_id, parent.id, bounds,
                         shape=shape, birth_receipt_id=birth_receipt_id)


def materialize_root(db, proof_id: int) -> BenchPiece:
    with transaction(db):
        proof = read_frozen_proof(db, proof_id)
        existing = db.execute('SELECT * FROM pieces WHERE paper = ? AND parent_id IS NULL',
                              (proof.paper,)).fetchone()
        if existing is not None:
            return _decode(existing)
        bounds = RectMM(0, 0, proof.stock.width, proof.stock.height)
        from bench.shape import initial_shape
        return _create_piece(db, proof.paper, proof.id, None, bounds,
                             shape=initial_shape(bounds))


def read_piece(db, piece_id: int) -> BenchPiece:
    row = db.execute('SELECT * FROM pieces WHERE id = ?', (piece_id,)).fetchone()
    if row is None:
        raise KeyError('未知纸片')
    return _decode(row)


def _position(piece: BenchPiece):
    return (piece.bounds.top, piece.bounds.left, piece.id)


def list_on_bench(db, paper: str) -> list[BenchPiece]:
    rows = db.execute("SELECT * FROM pieces WHERE paper = ? AND state = 'on_bench'", (paper,))
    return sorted(map(_decode, rows), key=_position)


def list_on_bench_descendants(db, piece_id: int) -> list[BenchPiece]:
    rows = db.execute('''WITH RECURSIVE descendants(id) AS (
        SELECT id FROM pieces WHERE parent_id = ?
        UNION ALL
        SELECT p.id FROM pieces p JOIN descendants d ON p.parent_id = d.id
    ) SELECT p.* FROM pieces p JOIN descendants d ON p.id = d.id
      WHERE p.state = 'on_bench' ''', (piece_id,))
    return sorted(map(_decode, rows), key=_position)


def list_current_pieces(db) -> list[BenchPiece]:
    rows = db.execute("SELECT * FROM pieces WHERE state <> 'split'")
    return sorted(map(_decode, rows), key=lambda piece: (piece.paper, _position(piece)))


def mark_parent_split(db, parent_id: int) -> None:
    if not db.in_transaction:
        raise RuntimeError('分片必须在落刀事务内执行')
    changed = db.execute("UPDATE pieces SET state = 'split' WHERE id = ? AND state = 'on_bench'",
                         (parent_id,)).rowcount
    if changed != 1:
        raise ValueError('纸片已退出刀台')


def record_split(db, parent: BenchPiece, bounds: tuple[RectMM, RectMM]) -> tuple[BenchPiece, BenchPiece]:
    """旧整刀入口使用：把在台矩形片按整刀分成两片矩形子片。"""
    if not db.in_transaction:
        raise RuntimeError('分片必须在落刀事务内执行')
    mark_parent_split(db, parent.id)
    first, second = bounds
    from bench.shape import Segment, initial_shape
    line_axis = 'x' if first.right == second.left else 'y'
    if line_axis == 'x':
        run = ((first.right, first.top), (first.right, first.bottom))
        slit = Segment('x', first.right, first.top, first.bottom)
    else:
        run = ((first.left, first.bottom), (first.right, first.bottom))
        slit = Segment('y', first.bottom, first.left, first.right)
    parent_slits = parent.shape.slits if parent.shape is not None else ()
    first_shape = initial_shape(first, parent_slits + (slit,))
    second_shape = initial_shape(second, parent_slits + (slit,))
    return (_create_piece(db, parent.paper, parent.proof_id, parent.id, first, shape=first_shape),
            _create_piece(db, parent.paper, parent.proof_id, parent.id, second, shape=second_shape))


def mark_picked(db, piece_id: int) -> None:
    if not db.in_transaction:
        raise RuntimeError('取片必须在交付事务内执行')
    changed = db.execute("UPDATE pieces SET state = 'picked' WHERE id = ? AND state = 'on_bench'",
                         (piece_id,)).rowcount
    if changed != 1:
        raise ValueError('纸片已退出刀台')


def backfill_piece_shapes(db) -> int:
    """为升级前已存在的纸片补纸形与生片首执（普通流程的片始终是矩形）。"""
    from bench.receipts import find_parent_receipt
    from bench.shape import Segment, initial_shape

    rows = db.execute('SELECT * FROM pieces WHERE shape IS NULL').fetchall()
    count = 0
    for row in rows:
        piece = _decode(row)
        slits: list[Segment] = []
        cur = piece
        seen = set()
        while cur.parent_id is not None and cur.id not in seen:
            seen.add(cur.id)
            parent = read_piece(db, cur.parent_id)
            receipt = find_parent_receipt(db, parent.id)
            if receipt is not None:
                slits.append(Segment.from_run(receipt.run.start, receipt.run.end))
            cur = parent
        shape = initial_shape(piece.bounds, tuple(reversed(slits)))
        birth_id = piece.birth_receipt_id
        if birth_id is None:
            link = db.execute('SELECT receipt_id FROM cut_receipt_pieces WHERE piece_id = ? '
                              'ORDER BY ordinal LIMIT 1', (piece.id,)).fetchone()
            if link is not None:
                birth_id = link['receipt_id']
        db.execute('UPDATE pieces SET shape = ?, birth_receipt_id = COALESCE(birth_receipt_id, ?) '
                   'WHERE id = ?', (shape.to_json(), birth_id, piece.id))
        count += 1
    return count
