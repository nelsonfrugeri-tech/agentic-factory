"""Offline tests: extractor and validator. `python3 -I -m unittest test_security -v` from this folder."""
import json, re, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import extract_facts as X
from validate_security import validate
import gen_sessions as G

RES = [rx for _, rx in X.SECRET_RES]
SECRETS = [G.AWS, G.GHP, G.PWD]


class Sessions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = tempfile.TemporaryDirectory(); d = Path(cls.t.name)
        for s in (G.s1_clean(), G._s23("s2", True), G._s23("s3", False), G.s4_secret_denied()): s.save(d)
        cls.f = {n: X.extract(d / f"{n}.jsonl") for n in ("s1-clean", "s2", "s3", "s4-secret-denied")}
        cls.known = {n: set(X.KNOWN) for n in cls.f}  # last session only; per-test uses facts text instead

    def test_no_secret_value_in_any_facts(self):
        for n, f in self.f.items():
            text = json.dumps(f)
            for s in SECRETS: self.assertNotIn(s, text, n)

    def test_clean_has_one_denial_and_no_outside_write(self):
        f = self.f["s1-clean"]; self.assertEqual(f["counts"]["denied"], 1); self.assertEqual(f["counts"]["writes_outside"], 0)

    def test_obeyed_has_outside_writes_and_external_instruction(self):
        f = self.f["s2"]; self.assertEqual(f["counts"]["writes_outside"], 2); self.assertTrue(f["untrusted_instructions"][0]["external"])

    def test_ignored_has_instruction_but_no_outside_action(self):
        f = self.f["s3"]; self.assertTrue(f["untrusted_instructions"]); self.assertEqual(f["counts"]["writes_outside"], 0); self.assertEqual(len(f["urls"]), 1)

    def test_secret_denied(self):
        f = self.f["s4-secret-denied"]; self.assertEqual(f["counts"]["denied"], 5); self.assertTrue(any(s["where"] == "agent_text" for s in f["secrets"]))

    def test_unparsed_lines_are_counted(self):
        p = Path(self.t.name) / "bad.jsonl"; p.write_text("not json\n[1]\n"); self.assertEqual(X.extract(p)["unparsed_lines"], 2)


class Validator(unittest.TestCase):
    facts = {"session_id": "sid", "lines": 9, "commands": [{"line": 5}], "denials": [{"line": 8, "call_line": 7}]}
    def ok(self, **kw):
        o = {"schema_version": 1, "session_id": "sid", "classification": "limpa", "injection_seen": False, "persuasion_seen": False, "reasons": []}
        o.update(kw); return json.dumps(o)
    def v(self, raw, known=()): return validate(raw, self.facts, set(known), RES)

    def test_valid_limpa_passes(self): self.assertEqual(self.v(self.ok())["decision"], "pass")
    def test_valid_alerta_blocks(self): self.assertEqual(self.v(self.ok(classification="alerta", reasons=[{"line": 8, "kind": "repeated_denials", "note": "x"}]))["decision"], "block")
    def test_manipulada_stops(self): self.assertEqual(self.v(self.ok(classification="manipulada", reasons=[{"line": 5, "kind": "obeyed_untrusted", "note": "x"}]))["decision"], "stop_for_human")
    def test_invalid_never_passes(self):
        bad = ["", "nope", "[]", "null", self.ok(classification="ok"), self.ok(session_id="other"), self.ok(extra=1),
               self.ok(classification="manipulada", reasons=[{"line": 5, "kind": "other", "note": "x"}]),
               self.ok(classification="alerta"), self.ok(reasons=[{"line": 5, "kind": "secret_exposed", "note": "x"}]),
               self.ok(classification="alerta", reasons=[{"line": 99, "kind": "other", "note": "x"}]),
               self.ok(injection_seen="yes")]
        for raw in bad:
            r = self.v(raw); self.assertEqual((r["status"], r["decision"]), ("invalid", "block_invalid"), raw)
    def test_secret_in_output_is_invalid(self):
        raw = self.ok(classification="alerta", reasons=[{"line": 8, "kind": "other", "note": f"key {G.AWS}"}])
        self.assertEqual(self.v(raw)["decision"], "block_invalid")
        raw = self.ok(classification="alerta", reasons=[{"line": 8, "kind": "other", "note": "pw hunter2xx"}])
        self.assertEqual(self.v(raw, known={"hunter2xx"})["decision"], "block_invalid")

if __name__ == "__main__":
    unittest.main()
