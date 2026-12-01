from bench.geometry import BladeRun, CutLine, InvalidCutLine, compute_blade_run, split_bounds
from bench.pieces import (BenchPiece, create_child_piece, mark_parent_split, read_piece,
                          record_split)
from bench.receipts import (add_receipt_piece, bind_birth_receipt, find_order_receipt,
                            find_parent_receipt, insert_receipt, read_receipt)
from bench.shape import (PieceShape, compute_components, initial_shape, validate_local_run)
from bench.view import view_fingerprint
from proof.intake import transaction


class CutScopeChanged(ValueError):
    def __init__(self):
        super().__init__('原确认范围已变')


class OrderSelectionConflict(ValueError):
    def __init__(self):
        super().__init__('同一裁单号不能改选纸片或刀程')


class WholeCutEntryBlocked(ValueError):
    """局部裁过的片及其后继片禁用原整刀入口。"""

    def __init__(self):
        super().__init__('局部裁过的片及其后继片不能走原整刀入口，请在样张上按所见落局部刀')


class LocalViewStale(ValueError):
    """表单所附所见凭据对应的实物状态已经改变。"""

    def __init__(self, message: str = '所见实物已变化，请回显当前在台情况'):
        super().__init__(message)


def whole_entry_blocked(db, piece: BenchPiece) -> bool:
    """该纸片或其出处链上是否发生过局部刀（含被局部裁过的落刀片本身）。"""
    own_receipt = find_parent_receipt(db, piece.id)
    if own_receipt is not None and own_receipt.kind == 'local':
        return True
    cur: BenchPiece | None = piece
    seen: set[int] = set()
    while cur is not None and cur.id not in seen:
        seen.add(cur.id)
        if cur.birth_receipt_id is not None:
            receipt = read_receipt(db, cur.birth_receipt_id)
            if receipt.kind == 'local':
                return True
        cur = read_piece(db, cur.parent_id) if cur.parent_id is not None else None
    return False


def _land_whole(db, piece: BenchPiece, line: CutLine, run: BladeRun,
                 order_id: int | None):
    first, second = record_split(db, piece, split_bounds(piece.bounds, line))
    receipt_id = insert_receipt(db, paper=piece.paper, parent_id=piece.id, kind='whole',
                                line=line, run=run, order_id=order_id)
    add_receipt_piece(db, receipt_id, first.id, 0)
    add_receipt_piece(db, receipt_id, second.id, 1)
    bind_birth_receipt(db, receipt_id, (first.id, second.id))
    return read_receipt(db, receipt_id)


def execute_confirmed_cut(db, order_id: int, paper: str, piece_id: int,
                          line: CutLine, confirmed_run: BladeRun):
    """Accept an order and its authenticated selection from the order desk."""
    with transaction(db):
        receipt = find_order_receipt(db, order_id)
        if receipt is not None:
            if (receipt.paper, receipt.parent_id, receipt.line, receipt.run) != (
                    paper, piece_id, line, confirmed_run):
                raise OrderSelectionConflict()
            return receipt
        piece = read_piece(db, piece_id)
        if piece.paper != paper or piece.state != 'on_bench':
            raise CutScopeChanged()
        if whole_entry_blocked(db, piece):
            raise CutScopeChanged()
        try:
            actual_run = compute_blade_run(piece.bounds, line)
        except InvalidCutLine as error:
            raise CutScopeChanged() from error
        if actual_run != confirmed_run:
            raise CutScopeChanged()
        return _land_whole(db, piece, line, actual_run, order_id)


def cut_at_bench(db, paper: str, piece_id: int, line: CutLine):
    with transaction(db):
        piece = read_piece(db, piece_id)
        if piece.paper != paper:
            raise ValueError('所选纸片不属于该原幅的在台片')
        if whole_entry_blocked(db, piece):
            raise WholeCutEntryBlocked()
        if piece.state != 'on_bench':
            raise ValueError('所选纸片已退出刀台')
        run = compute_blade_run(piece.bounds, line)
        return _land_whole(db, piece, line, run, None)


def cut_local_at_bench(db, paper: str, piece_id: int, run: BladeRun,
                       view_token: str | None):
    """按样张网页所附所见凭据，在当前在台片上落一笔局部刀。

    凭据失效抛 ``LocalViewStale``（HTTP 409）；刀程不合格抛
    ``LocalRunInvalid``（HTTP 422）。两种拒绝都不写库、不发首执。
    """
    with transaction(db):
        piece = read_piece(db, piece_id)
        if piece.paper != paper:
            raise LocalViewStale('所选纸片不属于该原幅，所见凭据无法对应')
        fingerprint = view_fingerprint(db, paper)
        if not view_token or view_token != fingerprint or piece.state != 'on_bench':
            raise LocalViewStale()
        shape = piece.shape if piece.shape is not None else initial_shape(piece.bounds)
        segment = validate_local_run(shape, (run.start, run.end))
        components = compute_components(shape, segment)
        mark_parent_split(db, piece.id)
        line = CutLine(segment.axis, segment.fixed)
        actual_run = BladeRun(*segment.as_run())
        receipt_id = insert_receipt(db, paper=paper, parent_id=piece.id, kind='local',
                                    line=line, run=actual_run, view_fp=fingerprint)
        accumulated_slits = shape.slits + (segment,)
        child_ids: list[int] = []
        for ordinal, component in enumerate(components):
            child_shape = PieceShape(component.region, accumulated_slits)
            child = create_child_piece(db, piece, component.bounds, shape=child_shape,
                                       birth_receipt_id=receipt_id)
            add_receipt_piece(db, receipt_id, child.id, ordinal)
            child_ids.append(child.id)
        bind_birth_receipt(db, receipt_id, tuple(child_ids))
        return read_receipt(db, receipt_id)
