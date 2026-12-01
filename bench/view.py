"""样张网页所附「所见凭据」：对该纸号当前实物状态的指纹。

指纹只覆盖会改变所见实物的表（纸片与首执），不含裁单等办理记录。
页面渲染时生成，局部刀提交时原样带回并比对；任何成功落刀或取片都会改变指纹，
被拒的 422/409 不写库，指纹保持不变，因此同一未变页面上的后续重试仍有效。
"""

import hashlib
import json


def view_fingerprint(db, paper: str) -> str:
    pieces = db.execute(
        '''SELECT id, parent_id, proof_id, state, bounds, shape, birth_receipt_id
           FROM pieces WHERE paper = ? ORDER BY id''', (paper,)).fetchall()
    receipts = db.execute(
        '''SELECT id, parent_id, kind, axis, position, run
           FROM cut_receipts WHERE paper = ? ORDER BY id''', (paper,)).fetchall()
    payload = json.dumps(
        {'pieces': [tuple(row) for row in pieces],
         'receipts': [tuple(row) for row in receipts]},
        ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:24]
