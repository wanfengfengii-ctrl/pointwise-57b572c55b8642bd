import re
import unittest

from tests.support import BrowserCase, NativePage


WINDOW = dict(left=1, top=1, right=3, bottom=3, margin_left=1, margin_top=1,
              margin_right=1, margin_bottom=1, orientation=0, grain="y")
TURNED = WINDOW | dict(left=2, right=4, orientation=90, grain="x")
WIDE = WINDOW | dict(top=0, right=8, margin_left=0, margin_top=0,
                     margin_right=0, margin_bottom=0)


class LocalCutScenarios(BrowserCase):
    def receipt(self, page):
        return NativePage(page).record_id("cut-receipt")

    def children(self, page):
        forms = NativePage(page).forms
        return {int(fields["piece_id"]) for method, action, fields in forms.values()
                if method == "post" and action == "/bench/pickup"}

    def lower_piece(self):
        proof, root, page = self.open_proof()
        horizontal, result = self.onsite(page, root, "y", 5)
        upper, lower = sorted(self.children(result))
        status, page = self.request(f"/proof?id={proof}")
        self.assertEqual(200, status, page)
        return proof, horizontal, upper, lower, page

    def local(self, page, piece, start, end, expected=201):
        status, body = self.submit(page, f"local-cut-{piece}", x0=start[0], y0=start[1],
                                   x1=end[0], y1=end[1])
        self.assertEqual(expected, status, body)
        if expected != 201:
            self.assertNotIn("cut-receipt", NativePage(body).elements)
        return body

    def proof_page(self, proof):
        status, body = self.request(f"/proof?id={proof}")
        self.assertEqual(200, status, body)
        return body

    def trial(self, pickup_page, fields):
        status, body = self.submit(pickup_page, "try-mount", **fields)
        self.assertEqual(201, status, body)
        return body

    def reject_fix(self, page, reason):
        parsed = NativePage(page)
        self.assertIn(reason, page)
        self.assertNotIn("fix-mount", parsed.forms)
        status, body = self.request("/mount/fix", {"trial_id": parsed.record_id("trial-record")})
        self.assertEqual(400, status, body)
        self.assertNotIn("mount-record", NativePage(body).elements)

    def fixed(self, trial):
        status, page = self.submit(trial, "fix-mount")
        self.assertEqual(201, status, page)
        return NativePage(page).record_id("mount-record")

    def ordinary_mount(self):
        _, home = self.request("/")
        fields = dict(paper="ORDINARY", width=10, height=10, grain="y", left=1, top=6,
                      right=3, bottom=8, margin_left=1, margin_top=1, margin_right=1, margin_bottom=1)
        status, draft = self.submit(home, "register-proof", **fields)
        self.assertEqual(201, status, draft)
        status, frozen = self.submit(draft, "freeze-proof")
        self.assertEqual(201, status, frozen)
        proof = NativePage(frozen).record_id("proof-record")
        page = self.proof_page(proof)
        root = NativePage(page).record_id("bench-root")
        receipt, result = self.onsite(page, root, "x", 4)
        _, pickup_page = self.pickup(result, min(self.children(result)))
        mount = self.fixed(self.trial(pickup_page, WINDOW | dict(top=6, bottom=8)))
        return receipt, mount

    def test_same_outline_slit_and_stale_permissions(self):
        proof, horizontal, _, lower, old = self.lower_piece()
        _, ordinary_order = self.issue(old, lower, axis="x", mm=7)
        short = self.local(old, lower, (2, 5), (2, 8))
        self.assertIn("(2,5) → (2,8)", short)
        successor, = self.children(short)
        fresh = self.proof_page(proof)
        self.assertIn("[0,10) × [5,10) mm", fresh)
        status, _ = self.request("/bench/pickup", {"cut_id": horizontal, "piece_id": successor})
        self.assertEqual(400, status)
        self.local(old, lower, (7, 6), (7, 8), expected=409)
        status, _ = self.submit(ordinary_order, "confirm-cut")
        self.assertEqual(409, status)
        for path in ("/orders/issue", "/bench/cut"):
            status, _ = self.request(path, dict(paper=self.paper, piece_id=successor, axis="x", mm=7))
            self.assertEqual(409, status)
        after = self.proof_page(proof)
        self.assertIn(f"local-cut-{successor}", NativePage(after).forms)
        _, pickup_page = self.pickup(short, successor)
        self.reject_fix(self.trial(pickup_page, WINDOW), "切缝")

    def test_joined_runs_missing_corner_and_mixed_book(self):
        proof, horizontal, upper, lower, page = self.lower_piece()
        first = self.local(page, lower, (6, 5), (6, 8))
        still_one, = self.children(first)
        current = self.proof_page(proof)
        self.local(current, still_one, (6, 6), (6, 8), expected=422)
        second = self.local(current, still_one, (6, 8), (10, 8))
        second_id = self.receipt(second)
        children = self.children(second)
        self.assertEqual(2, len(children))
        ready = []
        for child in sorted(children):
            pickup_id, pickup_page = self.pickup(second, child)
            trial = self.trial(pickup_page, TURNED)
            if "fix-mount" in NativePage(trial).forms:
                ready.append((pickup_id, pickup_page, trial))
        (pickup_id, pickup_page, trial), = ready
        self.reject_fix(self.trial(pickup_page, WIDE), "缺纸")
        local_mount = self.fixed(trial)
        ordinary_receipt, ordinary_mount = self.ordinary_mount()
        status, body = self.request("/handoff/seal", dict(mount_ids=f"{local_mount},{ordinary_mount}"))
        self.assertEqual(201, status, body)
        book = NativePage(body).record_id("handoff-record")
        status, original = self.request(f"/handoff?id={book}")
        self.assertEqual(200, status, original)
        self.assertIn(f"取片号 {pickup_id}", original)
        expected = ((horizontal, "(0,5) → (10,5)"), (self.receipt(first), "(6,5) → (6,8)"),
                    (second_id, "(6,8) → (10,8)"), (ordinary_receipt, "(4,0) → (4,10)"))
        positions = []
        for number, run in expected:
            self.assertRegex(original, rf"首执 {number} · 纸片 [0-9]+ · {re.escape(run)}")
            positions.append(original.index(f"首执 {number} ·"))
        self.assertEqual(sorted(positions), positions)
        self.onsite(self.proof_page(proof), upper, "x", 4)
        self.restart()
        status, reopened = self.request(f"/handoff?id={book}")
        self.assertEqual(200, status, reopened)
        divider = "<h2>当前余片</h2>"
        self.assertIn(divider, reopened)
        self.assertEqual(original.split(divider)[0], reopened.split(divider)[0])
        status, original_receipt = self.request(f"/bench/receipt?id={second_id}")
        self.assertEqual(200, status, original_receipt)
        self.assertEqual(children, self.children(original_receipt))

    def test_slit_along_mounting_edge(self):
        _, _, _, lower, page = self.lower_piece()
        result = self.local(page, lower, (4, 5), (4, 8))
        successor, = self.children(result)
        _, pickup_page = self.pickup(result, successor)
        self.fixed(self.trial(pickup_page, WINDOW))


if __name__ == "__main__":
    unittest.main(verbosity=2)
