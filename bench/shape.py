"""整数毫米刀程与纸片纸形的几何内核。

坐标沿用原幅左上起算：x 向右、y 向下，矩形为半开区间。局部刀是没有刀口宽度
的轴向线段；刀缝不扣面积。纸片的实际纸形用一组互不重叠（允许共边）的整数矩形
覆盖表示，已切刀缝用 ``Segment`` 表示。
"""

from dataclasses import dataclass

from proof.artwork import RectMM


class LocalRunInvalid(ValueError):
    """局部刀程不合格（非轴向、零长度、正长度区段两侧无纸或与旧缝重合）。"""


@dataclass(frozen=True)
class Segment:
    """一条轴向刀缝。

    ``axis='x'`` 表示竖刀线 ``x=fixed``，沿 y 从 ``lo`` 到 ``hi``；
    ``axis='y'`` 表示横刀线 ``y=fixed``，沿 x 从 ``lo`` 到 ``hi``。
    始终满足 ``lo < hi``。
    """

    axis: str
    fixed: int
    lo: int
    hi: int

    def __post_init__(self):
        if self.axis not in ('x', 'y') or any(type(value) is not int
                                             for value in (self.fixed, self.lo, self.hi)):
            raise LocalRunInvalid('刀程须为轴向整数毫米线段')
        if self.lo >= self.hi:
            raise LocalRunInvalid('刀程长度须为正整数毫米')

    @classmethod
    def from_run(cls, start: tuple[int, int], end: tuple[int, int]) -> 'Segment':
        (x0, y0), (x1, y1) = start, end
        if (x0, y0) == (x1, y1):
            raise LocalRunInvalid('刀程不能为零长度')
        if x0 == x1:
            if y0 == y1:
                raise LocalRunInvalid('刀程不能为零长度')
            return cls('x', x0, min(y0, y1), max(y0, y1))
        if y0 == y1:
            return cls('y', y0, min(x0, x1), max(x0, x1))
        raise LocalRunInvalid('刀程须为水平或竖直的轴向线段')

    def as_run(self) -> tuple[tuple[int, int], tuple[int, int]]:
        if self.axis == 'x':
            return (self.fixed, self.lo), (self.fixed, self.hi)
        return (self.lo, self.fixed), (self.hi, self.fixed)

    def collinear_overlap_positive(self, other: 'Segment') -> bool:
        """两条共线刀缝是否有正长度重合（仅端点相接不算）。"""
        if self.axis != other.axis or self.fixed != other.fixed:
            return False
        return max(self.lo, other.lo) < min(self.hi, other.hi)


@dataclass(frozen=True)
class PieceShape:
    """一片纸的实际纸形覆盖与其上全部刀缝（含把它从父片分出的旧刀）。"""

    region: tuple[RectMM, ...]
    slits: tuple[Segment, ...] = ()

    def to_json(self) -> str:
        import json
        return json.dumps({
            'region': [rect.as_list() for rect in self.region],
            'slits': [[seg.axis, seg.fixed, seg.lo, seg.hi] for seg in self.slits],
        }, ensure_ascii=False, separators=(',', ':'))


def shape_from_json(text: str | None, bounds: RectMM | None = None) -> PieceShape:
    import json
    if not text:
        if bounds is None:
            raise LocalRunInvalid('纸片缺少纸形记录')
        return PieceShape((bounds,), ())
    data = json.loads(text)
    region = tuple(RectMM(*item) for item in data.get('region', ()))
    slits = tuple(Segment(*item) for item in data.get('slits', ()))
    if not region:
        region = (bounds,) if bounds is not None else ()
    return PieceShape(region, slits)


def initial_shape(bounds: RectMM, slits: tuple[Segment, ...] = ()) -> PieceShape:
    return PieceShape((bounds,), tuple(slits))


def _rect_covers_cell(region: tuple[RectMM, ...], cell: RectMM) -> bool:
    return any(rect.left <= cell.left and rect.top <= cell.top
               and cell.right <= rect.right and cell.bottom <= rect.bottom
               for rect in region)


def validate_local_run(shape: PieceShape, run: tuple[tuple[int, int], tuple[int, int]]) -> Segment:
    """按题意核对所见片上的局部刀程，返回规范化刀缝。

    刀程的每个单位正长度区段两侧都必须有本片尚未切开的纸，且不得与已有刀缝
    正长度重合。端点允许落在纸边或旧缝上（端点本身不参与区段检查）。
    """
    segment = Segment.from_run(run[0], run[1])
    if segment.axis == 'x':
        c = segment.fixed
        for k in range(segment.lo, segment.hi):
            left_cell = RectMM(c - 1, k, c, k + 1)
            right_cell = RectMM(c, k, c + 1, k + 1)
            if not (_rect_covers_cell(shape.region, left_cell)
                    and _rect_covers_cell(shape.region, right_cell)):
                raise LocalRunInvalid('刀程正长度区段的一侧缺少本片尚未切开的纸')
    else:
        c = segment.fixed
        for k in range(segment.lo, segment.hi):
            above_cell = RectMM(k, c - 1, k + 1, c)
            below_cell = RectMM(k, c, k + 1, c + 1)
            if not (_rect_covers_cell(shape.region, above_cell)
                    and _rect_covers_cell(shape.region, below_cell)):
                raise LocalRunInvalid('刀程正长度区段的一侧缺少本片尚未切开的纸')
    for old in shape.slits:
        if segment.collinear_overlap_positive(old):
            raise LocalRunInvalid('刀程与已有切缝重合正长度，不能重复落刀')
    return segment


@dataclass(frozen=True)
class Component:
    bounds: RectMM
    region: tuple[RectMM, ...]


def _grid_coordinates(region: tuple[RectMM, ...], slits: tuple[Segment, ...]):
    xs: set[int] = set()
    ys: set[int] = set()
    for rect in region:
        xs.update((rect.left, rect.right))
        ys.update((rect.top, rect.bottom))
    for slit in slits:
        if slit.axis == 'x':
            xs.add(slit.fixed)
            ys.update((slit.lo, slit.hi))
        else:
            ys.add(slit.fixed)
            xs.update((slit.lo, slit.hi))
    return sorted(xs), sorted(ys)


def _edge_blocked(slits: tuple[Segment, ...], axis: str, fixed: int,
                  lo: int, hi: int) -> bool:
    """共享网格边 ``fixed`` 上的 ``[lo, hi)`` 段是否已被刀缝切开。"""
    for slit in slits:
        if slit.axis == axis and slit.fixed == fixed:
            if max(slit.lo, lo) < min(slit.hi, hi):
                return True
    return False


def compute_components(shape: PieceShape, new_slits: Segment | tuple[Segment, ...]
                      ) -> tuple[Component, ...]:
    """加入新刀缝后，把该片纸按边相连关系分成若干片。

    只用共边邻接做连通，仅在整数点相触的原子矩形不算相连。返回顺序与整刀
    约定一致：先上后下、先左后右。
    """
    added = (new_slits,) if isinstance(new_slits, Segment) else tuple(new_slits)
    slits = shape.slits + added
    xs, ys = _grid_coordinates(shape.region, slits)
    nx, ny = len(xs) - 1, len(ys) - 1
    paper = [[False] * ny for _ in range(nx)]
    for i in range(nx):
        for j in range(ny):
            cell = RectMM(xs[i], ys[j], xs[i + 1], ys[j + 1])
            paper[i][j] = _rect_covers_cell(shape.region, cell)

    seen = [[False] * ny for _ in range(nx)]
    components: list[list[tuple[int, int]]] = []
    for i in range(nx):
        for j in range(ny):
            if not paper[i][j] or seen[i][j]:
                continue
            stack = [(i, j)]
            seen[i][j] = True
            cells: list[tuple[int, int]] = []
            while stack:
                ci, cj = stack.pop()
                cells.append((ci, cj))
                if ci + 1 < nx and paper[ci + 1][cj] and not seen[ci + 1][cj]:
                    if not _edge_blocked(slits, 'x', xs[ci + 1], ys[cj], ys[cj + 1]):
                        seen[ci + 1][cj] = True
                        stack.append((ci + 1, cj))
                if ci - 1 >= 0 and paper[ci - 1][cj] and not seen[ci - 1][cj]:
                    if not _edge_blocked(slits, 'x', xs[ci], ys[cj], ys[cj + 1]):
                        seen[ci - 1][cj] = True
                        stack.append((ci - 1, cj))
                if cj + 1 < ny and paper[ci][cj + 1] and not seen[ci][cj + 1]:
                    if not _edge_blocked(slits, 'y', ys[cj + 1], xs[ci], xs[ci + 1]):
                        seen[ci][cj + 1] = True
                        stack.append((ci, cj + 1))
                if cj - 1 >= 0 and paper[ci][cj - 1] and not seen[ci][cj - 1]:
                    if not _edge_blocked(slits, 'y', ys[cj], xs[ci], xs[ci + 1]):
                        seen[ci][cj - 1] = True
                        stack.append((ci, cj - 1))
            components.append(cells)

    result: list[Component] = []
    for cells in components:
        rects = tuple(RectMM(xs[i], ys[j], xs[i + 1], ys[j + 1]) for i, j in cells)
        bounds = RectMM(min(r.left for r in rects), min(r.top for r in rects),
                        max(r.right for r in rects), max(r.bottom for r in rects))
        result.append(Component(bounds=bounds, region=rects))
    result.sort(key=lambda component: (component.bounds.top, component.bounds.left,
                                       component.bounds.bottom, component.bounds.right))
    return tuple(result)


def rect_fully_covered(region: tuple[RectMM, ...], target: RectMM) -> bool:
    """目标矩形（原幅坐标）是否全部落在纸形覆盖内。"""
    if target.width <= 0 or target.height <= 0:
        return False
    xs, ys = _grid_coordinates(region, ())
    xs = sorted(set(xs) | {target.left, target.right})
    ys = sorted(set(ys) | {target.top, target.bottom})
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            cell = RectMM(xs[i], ys[j], xs[i + 1], ys[j + 1])
            if (target.left <= cell.left and cell.right <= target.right
                    and target.top <= cell.top and cell.bottom <= target.bottom):
                if not _rect_covers_cell(region, cell):
                    return False
    return True


def slit_hits_envelope_interior(slit: Segment, envelope: RectMM) -> bool:
    """刀缝是否与承托外框（窗口加留量）的内部有正长度重合。

    落在外框边上或只交于一点都返回 False（贴边/碰点可用）。
    """
    if slit.axis == 'x':
        if not (envelope.left < slit.fixed < envelope.right):
            return False
        return max(slit.lo, envelope.top) < min(slit.hi, envelope.bottom)
    if not (envelope.top < slit.fixed < envelope.bottom):
        return False
    return max(slit.lo, envelope.left) < min(slit.hi, envelope.right)


def inverse_rotated_rect(outer: RectMM, width: int, height: int,
                         orientation: int) -> RectMM:
    """把转向后片内坐标中的外框反旋转回未转向的片外框内坐标。

    ``width``/``height`` 是片外框未转向时的宽高（原幅坐标单位）。
    """
    ol, ot, oright, ob = outer.as_list()
    if orientation == 90:
        return RectMM(ot, height - oright, ob, height - ol)
    if orientation == 180:
        return RectMM(width - oright, height - ob, width - ol, height - ot)
    if orientation == 270:
        return RectMM(width - ob, ol, width - ot, oright)
    return RectMM(ol, ot, oright, ob)


def envelope_in_original_coords(piece_bounds: RectMM, outer_rotated: RectMM,
                                orientation: int) -> RectMM:
    """转向后的窗口外框换算到原幅坐标（含片外框原点平移）。"""
    inner = inverse_rotated_rect(outer_rotated, piece_bounds.width,
                                  piece_bounds.height, orientation)
    return RectMM(inner.left + piece_bounds.left, inner.top + piece_bounds.top,
                 inner.right + piece_bounds.left, inner.bottom + piece_bounds.top)
