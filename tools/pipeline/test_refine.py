# -*- coding: utf-8 -*-
"""Offline test of the LLM-refine defence layers: bad JSON -> rejected,
bad partition -> rejected with specific error, valid+better -> accepted,
valid-but-not-better -> baseline kept. No model or network needed."""
import numpy as np
import refine

EN = ["The boy ran home.", "He was late.", "His mother waited."]
ZH = ["男孩跑回家，他遲到了。", "他的母親在等著。"]
ORIG = [([1, 2], [1]), ([3], [2])]          # correct grouping (window-local, 1-based)

def embed_stub(texts):
    """Deterministic fake embeddings: correct EN/ZH pairs get identical vectors."""
    table = {
        "The boy ran home. He was late.": [1, 0, 0], "男孩跑回家，他遲到了。": [1, 0, 0],
        "His mother waited.": [0, 1, 0], "他的母親在等著。": [0, 1, 0],
        "The boy ran home.": [.7, 0, .7], "He was late. His mother waited.": [0, .7, .7],
    }
    return np.array([table.get(t, [0, 0, 1]) for t in texts], dtype=float)

def run(name, responses, orig, expect_ok, expect_calls):
    client = refine.MockClient(responses)
    audit = {}
    ok, groups, log = refine.refine_window(client, embed_stub, EN, ZH, orig,
                                           audit=audit)
    status = "PASS" if (ok == expect_ok and client.calls == expect_calls) else "FAIL"
    print("%s %-28s ok=%s calls=%d" % (status, name, ok, client.calls))
    for l in log:
        print("       ", l)
    assert status == "PASS"
    assert len(audit["attempts"]) == expect_calls
    return client

# 1. garbage → invalid partition → finally correct: 3 calls, accepted
retry_client = run("retry-until-valid", [
    "I think the alignment is roughly like this...",                     # no JSON
    '[{"en":[1,2],"zh":[1]}]',                                           # missing E3/Z2
    '<think>E1+E2 match Z1.</think>[{"en":[1,2],"zh":[1]},{"en":[3],"zh":[2]}]',
], [([1], [1]), ([2, 3], [2])], True, 3)                                 # bad baseline → LLM fixes it
assert "Its exact output was:" in retry_client.prompts[1]

# 2. structurally valid but embedding arbiter says no improvement → keep baseline
run("arbiter-rejects", [
    '[{"en":[1],"zh":[1]},{"en":[2,3],"zh":[2]}]',                       # a wrong regrouping
], ORIG, False, 1)                                                       # good baseline defended

# 3. all attempts invalid → baseline kept
run("all-invalid-falls-back", [
    'nonsense', '[{"en":[1,1,2,3],"zh":[1,2]}]', '[{"en":[0,1],"zh":[1]}]',
], ORIG, False, 3)

# 4. A proposal cannot improve its average by dropping baseline-paired content.
run("no-new-gaps", [
    '[{"en":[1],"zh":[]},{"en":[2],"zh":[1]},{"en":[3],"zh":[2]}]',
] * 3, ORIG, False, 3)

# 5. An exact copy is recorded explicitly, and the baseline score is attached
# to the call without spending another embedding pass on identical groups.
unchanged_audit = {}
embed_calls = []
def counted_embed(texts):
    embed_calls.append(list(texts))
    return embed_stub(texts)
unchanged_client = refine.MockClient([
    '[{"en":[1,2],"zh":[1]},{"en":[3],"zh":[2]}]',
])
unchanged_ok, _, unchanged_log = refine.refine_window(
    unchanged_client, counted_embed, EN, ZH, ORIG, audit=unchanged_audit)
assert not unchanged_ok
assert len(embed_calls) == 1
assert unchanged_audit["attempts"][0]["unchanged"] is True
assert unchanged_audit["attempts"][0]["baseline_score"] == unchanged_audit["baseline_score"]
assert "UNCHANGED baseline" in unchanged_log[0]

invalid_audit = {}
refine.refine_window(
    refine.MockClient(["nonsense"] * 3), embed_stub, EN, ZH, ORIG,
    audit=invalid_audit)
assert len(invalid_audit["attempts"]) == 3
assert all(attempt["baseline_score"] == invalid_audit["baseline_score"]
           for attempt in invalid_audit["attempts"])

# Padded context around nearby low-score beads must be one window, otherwise
# the same boundary bead can be refined twice and invalidate score provenance.
window_beads = [([i], [i]) for i in range(5)]
assert refine.build_windows(
    window_beads, [0.9, 0.2, 0.9, 0.3, 0.9], loose_below=0.55) == [(0, 4)]

print("\nall refine defence tests passed ✓")
