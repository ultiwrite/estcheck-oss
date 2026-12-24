"""Tests for RFC 6962 Merkle inclusion and append-only consistency proofs."""
from __future__ import annotations

import hashlib
import unittest

from estcheck import merkle


class MerkleRFC6962Tests(unittest.TestCase):
    def test_empty_and_single_leaf_roots(self):
        self.assertEqual(merkle.merkle_root([]), hashlib.sha256(b"").hexdigest())
        self.assertEqual(
            merkle.merkle_root([b"leaf-0"]),
            hashlib.sha256(b"\x00leaf-0").hexdigest(),
        )

    def test_domain_separation_prevents_second_preimage(self):
        """Presenting an internal node concatenation as a leaf yields a different hash."""
        l0 = merkle.hash_leaf(b"a")
        l1 = merkle.hash_leaf(b"b")
        internal = merkle.hash_children(l0, l1)
        forged_leaf = merkle.hash_leaf(l0 + l1)
        self.assertNotEqual(internal, forged_leaf)

    def test_exhaustive_inclusion_proofs_sizes_1_to_25(self):
        for n in range(1, 26):
            leaves = [f"rec-{i:04d}" for i in range(n)]
            root = merkle.merkle_root(leaves)
            for idx in range(n):
                proof = merkle.inclusion_proof(leaves, idx)
                self.assertEqual(proof["merkle_root"], root)
                ver = merkle.verify_inclusion(
                    leaf=leaves[idx],
                    leaf_index=idx,
                    tree_size=n,
                    audit_path=proof["audit_path"],
                    expected_root=root,
                )
                self.assertTrue(ver["ok"], f"failed inclusion for n={n}, idx={idx}: {ver}")

    def test_batch_inclusion_proof_and_tamper_rejection(self):
        leaves = [f"obs-{i}" for i in range(13)]
        batch = merkle.batch_inclusion_proof(leaves, [0, 5, 12], checkpoint_id="ckpt-1")
        self.assertEqual(batch["count"], 3)
        for p in batch["proofs"]:
            ver = merkle.verify_inclusion(
                leaf=p["leaf_value"],
                leaf_index=p["leaf_index"],
                tree_size=batch["tree_size"],
                audit_path=p["audit_path"],
                expected_root=batch["merkle_root"],
            )
            self.assertTrue(ver["ok"])
            # Tampered leaf must fail
            bad = merkle.verify_inclusion(
                leaf=p["leaf_value"] + "-tampered",
                leaf_index=p["leaf_index"],
                tree_size=batch["tree_size"],
                audit_path=p["audit_path"],
                expected_root=batch["merkle_root"],
            )
            self.assertFalse(bad["ok"])

    def test_exhaustive_consistency_proofs_all_pairs_up_to_18(self):
        leaves = [f"entry-{i}" for i in range(18)]
        for new_size in range(1, 19):
            for old_size in range(0, new_size + 1):
                proof = merkle.consistency_proof(leaves, old_size, new_size)
                ver = merkle.verify_consistency(
                    old_size=old_size,
                    new_size=new_size,
                    old_root=proof["old_root"],
                    new_root=proof["new_root"],
                    consistency_path=proof["consistency_path"],
                )
                self.assertTrue(ver["ok"], f"consistency failed for ({old_size} -> {new_size}): {ver}")

    def test_forked_history_rejected_by_consistency_verification(self):
        leaves_v1 = [f"entry-{i}" for i in range(10)]
        leaves_fork = list(leaves_v1)
        leaves_fork[3] = "rewritten-entry-3"
        old_root = merkle.merkle_root(leaves_v1[:6])
        fork_proof = merkle.consistency_proof(leaves_fork, 6, 10)
        ver = merkle.verify_consistency(
            old_size=6,
            new_size=10,
            old_root=old_root,
            new_root=fork_proof["new_root"],
            consistency_path=fork_proof["consistency_path"],
        )
        self.assertFalse(ver["ok"])
        self.assertFalse(ver["old_root_matches"])


if __name__ == "__main__":
    unittest.main()
